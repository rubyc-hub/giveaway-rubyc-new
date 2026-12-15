import hmac


def role_for_token(supplied: str, manager_token: str, viewer_token: str) -> str | None:
    if hmac.compare_digest(supplied, manager_token):
        return "manager"
    if hmac.compare_digest(supplied, viewer_token):
        return "viewer"
    return None
