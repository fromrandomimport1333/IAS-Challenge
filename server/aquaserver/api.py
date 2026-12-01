"""The HTTP API the mobile app calls. API.md describes every endpoint.

Log in with POST /api/login, then send the token on every other call:
    Authorization: Bearer <token>
Interactive documentation: http://<server>:8000/docs
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from . import __version__
from .alerts import CAUSES
from .commands import CommandError
from .queries import controls_view, readings_series, tank_summary


class LoginIn(BaseModel):
    email: str
    password: str


class CommandIn(BaseModel):
    actuator: str = Field(examples=["heater"])
    action: str = Field(examples=["on"])
    duration_s: int | None = Field(default=None, examples=[1800])
    reason: str | None = Field(default=None, max_length=200)


class CauseIn(BaseModel):
    cause: str = Field(examples=list(CAUSES))


class MealIn(BaseModel):
    cap_g: float | None = Field(default=None, gt=0, examples=[50])  # None: the gate's cap
    reason: str | None = Field(default=None, max_length=200)


def create_app(s: Any) -> FastAPI:
    """s is the Services object from services.build_services()."""
    app = FastAPI(
        title="Nursery tank server",
        version=__version__,
        description="API for the staff mobile app. Log in with POST /api/login, then send "
                    "'Authorization: Bearer <token>' on every other call.",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cfg.server.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    bearer = HTTPBearer(auto_error=False)

    def current_user(creds: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict[str, Any]:
        if creds is None:
            raise HTTPException(401, "Log in first, then send 'Authorization: Bearer <token>'.")
        user = s.users.user_for_token(creds.credentials)
        if user is None:
            raise HTTPException(401, "Session expired or unknown. Log in again.")
        return user

    def operator(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if user["role"] != "operator":
            raise HTTPException(403, "Only operators can do this.")
        return user

    def run(action):
        """Turn a CommandError into the matching HTTP answer."""
        try:
            return action()
        except CommandError as exc:
            raise HTTPException(exc.http_status, exc.message) from exc

    # No login needed

    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, Any]:
        return {"ok": True, "mqtt_connected": s.link.connected, "server_time": s.now()}

    @app.post("/api/login", tags=["session"])
    def login(body: LoginIn) -> dict[str, Any]:
        result = s.users.login(body.email, body.password)
        if result is None:
            raise HTTPException(401, "Wrong email or password.")
        return result

    # Any logged-in user

    @app.post("/api/logout", status_code=204, tags=["session"])
    def logout(creds: HTTPAuthorizationCredentials | None = Depends(bearer),
               user: dict[str, Any] = Depends(current_user)) -> Response:
        s.users.logout(creds.credentials)
        return Response(status_code=204)

    @app.get("/api/me", tags=["session"])
    def me(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return user

    @app.get("/api/tank", tags=["data"])
    def tank(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return tank_summary(s)

    @app.get("/api/readings", tags=["data"])
    def readings(quantity: str,
                 minutes: int = Query(60, ge=1, le=10080),
                 max_points: int = Query(500, ge=10, le=5000),
                 user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        now = s.now()
        return {
            "quantity": quantity,
            "unit": s.cfg.units.get(quantity, ""),
            "points": readings_series(s.db, quantity, now - minutes * 60, now, max_points),
        }

    @app.get("/api/forecast", tags=["data"])
    def forecast(quantity: str, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        if quantity not in s.cfg.forecast.quantities:
            raise HTTPException(404, f"No forecast for '{quantity}'. Forecast quantities: "
                                     f"{', '.join(s.cfg.forecast.quantities)}.")
        return s.forecast.get(quantity)

    @app.get("/api/alerts", tags=["alerts"])
    def alerts(active: bool | None = None,
               limit: int = Query(50, ge=1, le=500),
               user: dict[str, Any] = Depends(current_user)) -> list[dict[str, Any]]:
        return s.alerts.list(active, limit)

    @app.post("/api/alerts/{alert_id}/acknowledge", tags=["alerts"])
    def acknowledge(alert_id: int, user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        alert = s.alerts.acknowledge(alert_id, user)
        if alert is None:
            raise HTTPException(404, f"No alert {alert_id}.")
        return alert

    @app.get("/api/controls", tags=["commands"])
    def controls(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return controls_view(s)

    @app.get("/api/commands", tags=["commands"])
    def list_commands(limit: int = Query(50, ge=1, le=500),
                      user: dict[str, Any] = Depends(current_user)) -> list[dict[str, Any]]:
        return s.commands.list(limit)

    @app.get("/api/feeding", tags=["feeding"])
    def feeding(user: dict[str, Any] = Depends(current_user)) -> dict[str, Any]:
        return s.feeding.status()

    @app.get("/api/meals", tags=["feeding"])
    def meals(days: int = Query(7, ge=1, le=90),
              user: dict[str, Any] = Depends(current_user)) -> list[dict[str, Any]]:
        return s.feeding.meals(days)

    # Operators only

    @app.post("/api/alerts/{alert_id}/cause", tags=["alerts"])
    def cause(alert_id: int, body: CauseIn, user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        try:
            alert = s.alerts.set_cause(alert_id, user, body.cause)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if alert is None:
            raise HTTPException(404, f"No alert {alert_id}.")
        return alert

    @app.post("/api/commands", tags=["commands"])
    def create_command(body: CommandIn, user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        return run(lambda: s.commands.create(user, body.actuator, body.action, body.duration_s, body.reason))

    @app.post("/api/commands/{command_id}/confirm", tags=["commands"])
    def confirm_command(command_id: str, user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        # Blocks until the node answers or ack_timeout_s runs out (10 s by default).
        return run(lambda: s.commands.confirm(user, command_id))

    @app.post("/api/commands/{command_id}/cancel", tags=["commands"])
    def cancel_command(command_id: str, user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        return run(lambda: s.commands.cancel(user, command_id))

    @app.post("/api/feeding/start", tags=["feeding"])
    def feeding_start(body: MealIn | None = None, user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        # Returns a prepared command: confirm it like any other command.
        body = body or MealIn()
        return run(lambda: s.feeding.start(user, body.cap_g, body.reason))

    @app.post("/api/feeding/stop", tags=["feeding"])
    def feeding_stop(user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        return run(lambda: s.feeding.stop(user))

    @app.post("/api/feeding/skip", tags=["feeding"])
    def feeding_skip(user: dict[str, Any] = Depends(operator)) -> dict[str, Any]:
        return run(lambda: s.feeding.skip(user))

    return app
