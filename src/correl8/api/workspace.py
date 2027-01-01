"""Notes, tasks, saved views, side-by-side compare and the home page."""
from __future__ import annotations

import datetime as dt
from typing import Literal
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from correl8 import workspace
from correl8.api.core import Body, Signed, done, ok

router = APIRouter()


class NewNote(Body):
    body: str = Field(min_length=1, max_length=20_000)


class NewTask(Body):
    title: str = Field(min_length=1, max_length=300)
    due: dt.date | None = None
    assignee_id: UUID | None = None


class TaskChanges(Body):
    title: str | None = Field(None, max_length=300)
    due: dt.date | None = None
    assignee_id: UUID | None = None
    done: bool | None = None


class NewView(Body):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["INDIVIDUAL", "GROUP"]
    params: dict[str, str]
    shared: bool = False


@router.get("/home")
def home(ctx: Signed):
    return ok(workspace.home(ctx.conn, ctx.user))


@router.post("/profiles/{id}/notes")
def add_note(ctx: Signed, id: UUID, body: NewNote):
    return ok(workspace.add_note(ctx.conn, ctx.user, id, body.body))


@router.delete("/notes/{id}")
def remove_note(ctx: Signed, id: UUID):
    workspace.remove_note(ctx.conn, ctx.user, id)
    return done()


@router.post("/profiles/{id}/tasks")
def add_task(ctx: Signed, id: UUID, body: NewTask):
    return ok(workspace.add_task(ctx.conn, ctx.user, id, **body.model_dump()))


@router.patch("/tasks/{id}")
def change_task(ctx: Signed, id: UUID, body: TaskChanges):
    return ok(workspace.change_task(ctx.conn, ctx.user, id, body.model_dump(exclude_unset=True)))


@router.get("/tasks")
def tasks(ctx: Signed, mine: bool = False, done: bool = False):
    return ok(workspace.tasks(ctx.conn, ctx.user, mine=mine, done=done))


@router.get("/compare")
def compare(ctx: Signed, a: UUID, b: UUID):
    return ok(workspace.compare(ctx.conn, ctx.user, a, b))


@router.get("/views")
def views(ctx: Signed):
    return ok(workspace.saved_views(ctx.conn, ctx.user))


@router.post("/views")
def save_view(ctx: Signed, body: NewView):
    return ok(workspace.save_view(ctx.conn, ctx.user, **body.model_dump()))


@router.delete("/views/{id}")
def remove_view(ctx: Signed, id: UUID):
    workspace.remove_view(ctx.conn, ctx.user, id)
    return done()
