import secrets
import string

#AI

ALPHABET = string.ascii_letters + string.digits  # A-Z, a-z, 0-9

def random_name(n=5):
    return "".join(secrets.choice(ALPHABET) for _ in range(n))
