"""Generate an Argon2 password hash for production environment variables."""
import argparse
import getpass

from argon2 import PasswordHasher


parser = argparse.ArgumentParser()
parser.add_argument("password", nargs="?")
args = parser.parse_args()
password = args.password or getpass.getpass("Password: ")
print(PasswordHasher().hash(password))
