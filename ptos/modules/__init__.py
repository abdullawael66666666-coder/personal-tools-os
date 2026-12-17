"""Module registry. Each module: NAME, init(ctx), routes()."""
from . import (
    automation,
    backup,
    dashboard,
    data_extraction,
    documents,
    knowledge,
    life_os,
    local_ai,
    medical,
    pdf_studio,
    privacy,
    prompt_studio,
    settings,
)

MODULES = [
    dashboard,
    medical,
    life_os,
    documents,
    pdf_studio,
    prompt_studio,
    knowledge,
    data_extraction,
    privacy,
    automation,
    local_ai,
    backup,
    settings,
]
