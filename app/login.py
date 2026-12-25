"""One shared password for the whole app. Set APP_PASSWORD to turn it on.

After the right password, the browser keeps a cookie. The cookie is made from the password, so it
cannot be invented without knowing it, and changing the password signs everyone out.
"""
import hashlib
import hmac
import os
import time

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from app.paths import STATIC

COOKIE = "invoice_desk"
OPEN = {"/login", "/health", "/static/style.css"}     # the only addresses that work without the password
THIRTY_DAYS = 30 * 24 * 60 * 60


def password() -> str:
    return os.getenv("APP_PASSWORD", "")


def pass_for(secret: str) -> str:
    return hmac.new(secret.encode(), b"signed in to invoice desk", hashlib.sha256).hexdigest()


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def add_login(app: FastAPI):
    @app.middleware("http")
    async def check(request: Request, call_next):
        secret = password()
        if secret and request.url.path not in OPEN and not same(request.cookies.get(COOKIE, ""), pass_for(secret)):
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "Please sign in again: reload this page."}, status_code=401)
            return RedirectResponse("/login", status_code=303)
        return await call_next(request)

    @app.get("/login")
    def page():
        return FileResponse(STATIC / "login.html")

    @app.post("/login")
    def sign_in(request: Request, word: str = Form("", alias="password")):
        secret = password()
        if not secret or not same(word.strip(), secret):
            time.sleep(1)      # slows down anyone guessing
            return RedirectResponse("/login?wrong=1", status_code=303)
        answer = RedirectResponse("/", status_code=303)
        https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        answer.set_cookie(COOKIE, pass_for(secret), max_age=THIRTY_DAYS, httponly=True, samesite="lax", secure=https)
        return answer
