from cryptography.fernet import Fernet


class Vault:
    def __init__(self, key):
        self.cipher = Fernet(key.encode())

    def seal(self, value):
        return self.cipher.encrypt(value.encode()).decode() if value else ""

    def open(self, value):
        return self.cipher.decrypt(value.encode()).decode() if value else ""


def public_record(record):
    result = {k: v for k, v in record.items() if k not in {"secret", "birth"}}
    if "secret" in record:
        result["has_api_key"] = bool(record["secret"])
    return result
