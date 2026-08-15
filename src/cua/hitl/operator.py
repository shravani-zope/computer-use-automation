"""Minimal operator surface: the live headed browser + this CLI.

A full co-browsing console would consume the same control.json /
intervention.json / CDP endpoint. We mock the chrome, not the handoff.
"""

from __future__ import annotations

from cua.hitl.control import ControlPlane
from cua.session.store import SessionStore


def resume(session_id: str, note: str) -> None:
    ControlPlane(SessionStore(), session_id).resume(note)


def abort(session_id: str, note: str) -> None:
    ControlPlane(SessionStore(), session_id).abort(note)


def take(session_id: str, note: str | None = None) -> None:
    ControlPlane(SessionStore(), session_id).take_control(note)
