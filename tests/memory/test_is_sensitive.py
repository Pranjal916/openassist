"""`curate.is_sensitive`'s credential shapes: the check nightly curation relies on."""

from __future__ import annotations

import pytest

from core.memory.app import curate


@pytest.mark.parametrize("text", [
    "DATABASE_URL: postgres://app_user:hunter2@db.example.com:5432/prod",
    "DATABASE_URL=postgres://app_user:hunter2@db.example.com:5432/prod",
    "the mirror is https://deploy:s3cr3t@mirror.example.com/repo",
    "clone from https://ghp_abcdefghijklmnop1234@git.example.com/org/repo.git",
    "SENTRY_DSN=https://abc@o1.ingest.example.com/2",
    "AZURE_STORAGE_CONNECTION_STRING=DefaultEndpointsProtocol=https;AccountKey=xyz",
    "STRIPE_KEY: rk_live_abc",
    "AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI",
    "GITHUB_TOKEN=gho_abc123",
    "DB_PASSWORD: correcthorse",
    "SMTP_PASS=letmein",
    "OPENAI_API_KEY: sk-abc",
    "BASIC_AUTH=admin:admin",
    "Authorization: Basic dXNlcjpwYXNz",
])
def test_a_credential_bearing_shape_is_sensitive(text):
    assert curate.is_sensitive(text), text


@pytest.mark.parametrize("text", [
    "the docs are at https://example.com/path",
    "PUBLIC_URL=https://example.com/app",
    "Author: Linus Torvalds",
    "KEY-T3A-run-1: 3a7ae52523",
    "the owner's author page is https://example.com/authors/me",
    "mail the owner at owner@example.com",
    "git@git.example.com:org/repo.git is the remote",
    "The owner prefers token-based auth over sessions",
    "Authentication: moved to Okta",
    "OAuth: done for Gmail",
])
def test_an_ordinary_line_is_not(text):
    assert not curate.is_sensitive(text), text
