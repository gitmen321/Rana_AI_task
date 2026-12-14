import os
import secrets
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials


basic = HTTPBasic()

DEMO_WORKSPACES = {
    "demo-a": ("DEMO_A_PASSWORD", UUID("00000000-0000-4000-8000-000000000001")),
    "demo-b": ("DEMO_B_PASSWORD", UUID("00000000-0000-4000-8000-000000000002")),
}


def demo_workspace(credentials: HTTPBasicCredentials = Depends(basic)) -> UUID:
    entry = DEMO_WORKSPACES.get(credentials.username)
    if entry is not None:
        password_env, workspace_id = entry
        expected = os.environ.get(password_env)
        if expected and secrets.compare_digest(credentials.password, expected):
            return workspace_id
    raise HTTPException(
        status_code=401,
        detail="Invalid demo credentials",
        headers={"WWW-Authenticate": "Basic"},
    )
