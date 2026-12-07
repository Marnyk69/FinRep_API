import os
import threading

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

# Argon2id password hashing.
_hasher = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)

# Limit on parallel hashing.
_slots = threading.BoundedSemaphore(int(os.getenv("ARGON2_MAX_PARALLEL", "4")))


def hash_password(password: str):
    with _slots:
        return _hasher.hash(password)


def verify_password(plain_password, hashed_password):
    with _slots:
        try:
            return _hasher.verify(hashed_password, plain_password)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False
