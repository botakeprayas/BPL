"""Public pages: no login. Live matches list, Match Center (Live / Scorecard / Commentary / Summary), the full
printable scorecard, PDF and image downloads, the live-update WebSocket, share link and QR code.
Rate limited per visitor IP (downloads have their own, lower limit)."""
import asyncio
import io
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.models import Match
from app.ratelimit import client_ip, export_rate_limit, public_rate_limit, ws_cap
from app.realtime import manager
from app.services import ValidationError, matchcenter, scoring_service
from app.services.scorecard_export import export_cache, render_pdf, render_png, safe_filename
from app.templating import templates

router = APIRouter(dependencies=[Depends(public_rate_limit)])
ws_router = APIRouter()

TAB_TEMPLATES = {"live": "_mc_live.html", "scorecard": "_mc_scorecard.html",
                 "commentary": "_mc_commentary.html", "summary": "_mc_summary.html"}
NO_CACHE = {"Cache-Control": "no-store"}


def _ctx(db, match_id: int):
    try:
        return scoring_service.load(db, match_id)
    except ValidationError:
        raise HTTPException(status_code=404, detail="Match not found")


def _base_url(request: Request) -> str:
    return get_settings().public_base_url.rstrip("/") or str(request.base_url).rstrip("/")


def _share_url(request: Request, match_id: int) -> str:
    return f"{_base_url(request)}/m/{match_id}"


def _panel(ctx, tab: str, inn: int | None) -> dict:
    if tab == "live":
        return {"live": matchcenter.live_panel(ctx)}
    if tab == "scorecard":
        return {"cards": matchcenter.scorecard(ctx)}
    if tab == "commentary":
        return {"comm": matchcenter.commentary_view(ctx, inn)}
    return {"summary": matchcenter.summary(ctx)}


def _one_line(header: dict) -> str:
    """'Alpha 34/2 (2.0 ov), Bravo 26/2 (2.0 ov) - Alpha won by 8 runs' for chat messages and link previews."""
    scores = ", ".join(f"{l['team']} {l['runs']}/{l['wickets']} ({l['overs']} ov)" for l in header["lines"])
    tail = header["result"] or header["chase"]
    return " - ".join(p for p in (scores, tail) if p)


def _sharing(request: Request, match_id: int, header: dict) -> dict:
    url = _share_url(request, match_id)
    line = _one_line(header)
    text = f"{header['title']}" + (f": {line}" if line else "") + f"\n{url}"
    return {"share_url": url, "wa_url": "https://wa.me/?text=" + quote(text),
            "og": {"title": header["title"], "description": line or "BPL Box Cricket", "url": url,
                   "image": f"{_base_url(request)}/m/{match_id}/scorecard.png?card=summary"}}


# ------------------------------------------------------------------ live list
@router.get("/live")
def live_page(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "public_live.html",
                                      {"lists": matchcenter.match_lists(db), "page_title": "Live"}, headers=NO_CACHE)


@router.get("/live/list")
def live_list(request: Request, db: Session = Depends(get_db)):
    return templates.TemplateResponse(request, "_live_list.html", {"lists": matchcenter.match_lists(db)}, headers=NO_CACHE)


# ------------------------------------------------------------------ match center
@router.get("/m/{match_id}")
def match_center(match_id: int, request: Request, tab: str = "live", inn: int | None = None,
                 db: Session = Depends(get_db)):
    ctx = _ctx(db, match_id)
    tab = tab if tab in TAB_TEMPLATES else "live"
    head = matchcenter.header(ctx)
    context = {"m": ctx.match, "header": head, "tab": tab, "tabs": matchcenter.TABS,
               "tab_template": TAB_TEMPLATES[tab], "qr_ok": matchcenter.qr_available(),
               "version": matchcenter.version(db, match_id), "page_title": head["title"],
               **_sharing(request, match_id, head), **_panel(ctx, tab, inn)}
    return templates.TemplateResponse(request, "match_center.html", context, headers=NO_CACHE)


@router.get("/m/{match_id}/tab/{tab}")
def match_tab(match_id: int, tab: str, request: Request, inn: int | None = None, db: Session = Depends(get_db)):
    if tab not in TAB_TEMPLATES:
        raise HTTPException(status_code=404, detail="No such tab")
    ctx = _ctx(db, match_id)
    context = {"m": ctx.match, "header": matchcenter.header(ctx), "tab": tab, **_panel(ctx, tab, inn)}
    return templates.TemplateResponse(request, TAB_TEMPLATES[tab], context,
                                      headers={**NO_CACHE, "X-Match-Version": matchcenter.version(db, match_id)})


@router.get("/m/{match_id}/version")
def match_version(match_id: int, db: Session = Depends(get_db)):
    v = matchcenter.version(db, match_id)
    if not v:
        raise HTTPException(status_code=404, detail="Match not found")
    return JSONResponse({"v": v}, headers=NO_CACHE)


@router.get("/m/{match_id}/qr.svg")
def match_qr(match_id: int, request: Request, db: Session = Depends(get_db)):
    if db.get(Match, match_id) is None:
        raise HTTPException(status_code=404, detail="Match not found")
    try:
        import segno
    except ImportError:
        raise HTTPException(status_code=404, detail="QR codes need the 'segno' package (pip install -r requirements.txt)")
    buf = io.BytesIO()
    segno.make(_share_url(request, match_id), error="m").save(buf, kind="svg", scale=6, border=2)
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})


# ------------------------------------------------------------------ full scorecard, PDF, image
@router.get("/m/{match_id}/scorecard")
def scorecard_page(match_id: int, request: Request, db: Session = Depends(get_db)):
    """The complete scorecard as a page (print-friendly): both innings, extras, fall of wickets, bowling."""
    ctx = _ctx(db, match_id)
    head = matchcenter.header(ctx)
    context = {"m": ctx.match, "header": head, "cards": matchcenter.scorecard(ctx), "summary": matchcenter.summary(ctx),
               "page_title": f"{head['title']} - scorecard", **_sharing(request, match_id, head)}
    return templates.TemplateResponse(request, "scorecard.html", context, headers=NO_CACHE)


def _export_bytes(db, ctx, match_id: int, kind: str, card: str = "full") -> bytes:
    """Render once per scoreboard change; later requests for the same state come from the cache."""
    key = (match_id, kind, card, matchcenter.version(db, match_id))
    blob = export_cache.get(key)
    if blob is None:
        s = get_settings()
        data = matchcenter.export_payload(db, ctx)
        try:
            if kind == "pdf":
                blob = render_pdf(data, font_path=s.pdf_font_path or None, bold_font_path=s.pdf_font_bold_path or None)
            else:
                blob = render_png(data, card, font_path=s.image_font_path or None, bold_font_path=s.image_font_bold_path or None)
        except ImportError:
            raise HTTPException(status_code=501, detail="PDF and image export need reportlab and pillow "
                                                        "(pip install -r requirements.txt).")
        export_cache.put(key, blob)
    return blob


@router.get("/m/{match_id}/scorecard.pdf", dependencies=[Depends(export_rate_limit)])
def scorecard_pdf(match_id: int, download: int = 1, db: Session = Depends(get_db)):
    ctx = _ctx(db, match_id)
    head = matchcenter.header(ctx)
    name = safe_filename(head["title"], ctx.match.scheduled_at, "pdf")
    return Response(_export_bytes(db, ctx, match_id, "pdf"), media_type="application/pdf", headers={
        "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"', "Cache-Control": "no-cache"})


@router.get("/m/{match_id}/scorecard.png", dependencies=[Depends(export_rate_limit)])
def scorecard_png(match_id: int, card: str = "full", download: int = 0, db: Session = Depends(get_db)):
    """card=full: the whole scorecard, 1080 px wide. card=summary: a 1200x630 result card (WhatsApp link preview)."""
    card = "summary" if card == "summary" else "full"
    ctx = _ctx(db, match_id)
    head = matchcenter.header(ctx)
    name = safe_filename(head["title"], ctx.match.scheduled_at, "png", "result" if card == "summary" else "scorecard")
    return Response(_export_bytes(db, ctx, match_id, "png", card), media_type="image/png", headers={
        "Content-Disposition": f'{"attachment" if download else "inline"}; filename="{name}"', "Cache-Control": "public, max-age=30"})


# ------------------------------------------------------------------ live updates
@ws_router.websocket("/ws/m/{match_id}")
async def match_socket(ws: WebSocket, match_id: int):
    """Spectators connect here. They get {"type": "update"} whenever the scorer changes the match, then
    re-fetch what they are showing. The page also sends "ping" now and then to keep the connection alive."""
    ip = client_ip(ws)
    await ws.accept()
    if match_id <= 0 or not ws_cap.acquire(ip, get_settings().ws_max_per_ip):
        await ws.close(code=1013)  # "try again later"
        return
    conn = manager.connect(match_id)
    try:
        await ws.send_json({"type": "hello", "match_id": match_id, "seq": manager.seq(match_id)})

        async def pump():
            while True:
                await ws.send_json(await conn.queue.get())

        async def listen():
            while True:
                await ws.receive_text()  # raises when the spectator goes away

        tasks = [asyncio.create_task(pump()), asyncio.create_task(listen())]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in pending:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    finally:
        manager.disconnect(match_id, conn)
        ws_cap.release(ip)