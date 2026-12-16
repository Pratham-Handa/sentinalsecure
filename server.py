from pathlib import Path

import streamlit as st
from fastapi import FastAPI


dashboard = st.App(Path(__file__).with_name("app.py"))
app = FastAPI(lifespan=dashboard.lifespan(), docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/", dashboard)
