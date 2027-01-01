name = "openai_compat"
binary_env = None
default_port = 8000


def doctor_check():
    return True  # No local binary required.


def build_serve_command(profile, host, port):
    raise ValueError("External servers are managed by their provider")


def parse_health(payload):
    if isinstance(payload, dict) and (payload.get("status") == "ok" or isinstance(payload.get("data"), list)):
        return payload
