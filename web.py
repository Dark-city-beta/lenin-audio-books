import os
import re
import json


import threading
import time
import urllib.request
from flask import Flask, render_template_string, request, jsonify, send_file
import config
from src import jobs
from src.book_import import import_book, BookImportError, SUPPORTED_EXTS, SUPPORTED_HINT
from src.moods import MOODS

app = Flask(__name__)
_engine = None  # TTSEngine для сэмплов, создаётся при первом запросе

# Состояние приложения
state = {
    "file": None,
    "file_name": None,
    "narrator": config.DEFAULT_NARRATOR_VOICE,
    "excluded": set(),
    "disabled_subgroups": set(),
    "export_format": getattr(config, "DEFAULT_EXPORT_FORMAT", "both"),
    "jingle_style": getattr(config, "DEFAULT_JINGLE_STYLE", "none"),
    "speed": config.DEFAULT_SPEED,
    "analysis_mode": getattr(config, "DEFAULT_ANALYSIS_MODE", "hybrid"),
    "series": "",  # серия книг, заданная вручную ("" = определить по книге)
    "universe": "",  # вселенная словаря ударений: "" = по книге, "none" = без неё, иначе имя из universes/
    "synth": "espeech",  # синтез: espeech (Qwen/ESpeech на ноутбуке) или silero (резерв CPU Freeman)
    "live_qwen_only": False,  # режим «Только живые (Qwen)»: подсвеченная кнопка и блокировка голосов Silero/СНГ
    "moods": False,  # живое чтение: настроение сцены и образцы голоса под него (src/moods.py, только ESpeech)
    "is_running": False,
    "is_analyzing": False,
    "current_stage": "Ожидание",
    "progress_lines": [],
    "result_file": None,
    "result_mp3": None,
    "result_m4b": None,
    "error": None,
    "import_note": None,
    "script": None,
    "characters": [],  # list of {"name": str, "gender": str, "count": int, "voice": str}
}

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{{ project_name }}: студия аудиокниг</title>
    <link rel="icon" type="image/svg+xml" href="/favicon.svg">
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500;600&family=IBM+Plex+Sans:wght@400;600&display=swap" rel="stylesheet">
    <style>
        :root {
            color-scheme: dark;
            --bg: #020805;
            --panel: #06140b;
            --panel-2: #081a0f;
            --inset: rgba(0, 0, 0, 0.38);
            --line: #2b8a4b;
            --line-dim: #17492a;
            --line-faint: #0f2e1a;
            --green: #58f58a;
            --green-dim: #3fb866;
            --text: #d3ecd9;
            --muted: #7d9a86;
            --amber: #ffd23f;
            --orange: #ff9b3d;
            --red: #ff4b45;
            --cyan: #4fd8ff;
            --violet: #c98bff;
            --ink: #021a0b;
            --mono: 'IBM Plex Mono', 'Cascadia Mono', Consolas, 'Courier New', monospace;
            --sans: 'IBM Plex Sans', 'Segoe UI', Roboto, Arial, sans-serif;
            --cut: 14px;
        }
        * { box-sizing: border-box; margin: 0; padding: 0; }
        html { background: var(--bg); }
        body {
            font-family: var(--sans);
            font-size: 14px;
            line-height: 1.45;
            background: radial-gradient(130% 90% at 50% 0%, #06200f 0%, #031009 45%, var(--bg) 100%) fixed;
            color: var(--text);
            padding: 22px 16px 40px;
            min-height: 100vh;
        }
        /* Фон: падающие нули и единицы, экранные строки, затемнение по краям */
        #matrix { position: fixed; inset: 0; width: 100%; height: 100%; z-index: 0; pointer-events: none; opacity: 0.7; }
        body::before {
            content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 40;
            background: radial-gradient(ellipse at center, transparent 55%, rgba(0, 0, 0, 0.55) 100%);
        }
        body::after {
            content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 41;
            background: repeating-linear-gradient(to bottom, transparent 0, transparent 2px, rgba(0, 0, 0, 0.16) 3px, transparent 4px);
        }
        .container { position: relative; z-index: 1; max-width: 980px; margin: 0 auto; }
        a { color: var(--cyan); }
        code { font-family: var(--mono); color: var(--green); background: var(--inset); padding: 0 4px; }
        b, strong { color: #fff; font-weight: 600; }

        /* Шапка */
        .top { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; margin-bottom: 22px; }
        .brand { display: flex; align-items: center; gap: 14px; min-width: 0; }
        .logo { width: 54px; height: 54px; border-radius: 6px; flex-shrink: 0; box-shadow: 0 0 0 1px rgba(255, 75, 69, 0.6), 0 0 18px rgba(255, 75, 69, 0.45); }
        h1 {
            font-family: var(--mono); font-weight: 600; font-size: 28px; line-height: 1.15; letter-spacing: 0.5px;
            color: var(--red); text-shadow: 0 0 8px rgba(255, 75, 69, 0.65), 0 0 22px rgba(255, 75, 69, 0.25);
        }
        h1 .name { text-transform: uppercase; }
        h1 .edition { white-space: nowrap; }
        .subtitle { font-family: var(--mono); font-size: 13px; color: var(--green); margin-top: 6px; letter-spacing: 0.3px; text-shadow: 0 0 6px rgba(88, 245, 138, 0.45); }
        .cursor { display: inline-block; margin-left: 4px; animation: blink 1.1s steps(1) infinite; }
        @keyframes blink { 50% { opacity: 0; } }
        .sys {
            font-family: var(--mono); font-size: 12px; color: var(--muted); text-align: right; line-height: 1.55;
            white-space: nowrap; flex-shrink: 0; padding-top: 2px;
        }
        .sys b { color: var(--text); font-weight: 500; }
        .sys .ok { color: var(--green); }
        .sys .bad { color: var(--red); }
        .sys .granted { color: var(--green); margin-top: 6px; text-shadow: 0 0 6px rgba(88, 245, 138, 0.5); }
        .sys .granted span { color: var(--green-dim); }

        /* Карточки: рамка со срезанными углами и внутренней подсветкой */
        .card {
            position: relative; margin-bottom: 20px; padding: 22px 24px;
            background: var(--line);
            clip-path: polygon(var(--cut) 0, 100% 0, 100% calc(100% - var(--cut)), calc(100% - var(--cut)) 100%, 0 100%, 0 var(--cut));
        }
        .card::before {
            content: ""; position: absolute; inset: 1px; z-index: 0;
            background: radial-gradient(120% 100% at 50% 0%, #0b2615 0%, var(--panel) 55%, #040e08 100%);
            clip-path: polygon(var(--cut) 0, 100% 0, 100% calc(100% - var(--cut)), calc(100% - var(--cut)) 100%, 0 100%, 0 var(--cut));
            box-shadow: inset 0 0 40px rgba(88, 245, 138, 0.06);
        }
        .card::after {
            content: ""; position: absolute; inset: 6px; z-index: 0; pointer-events: none;
            border: 1px solid rgba(88, 245, 138, 0.09);
        }
        .card > * { position: relative; z-index: 1; }
        .card h2 {
            font-family: var(--mono); font-size: 16px; font-weight: 500; color: #e6f7ea;
            text-transform: uppercase; letter-spacing: 0.6px; margin-bottom: 16px;
            display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap;
            text-shadow: 0 0 6px rgba(88, 245, 138, 0.3);
        }
        .card h2 i { font-style: normal; color: var(--green-dim); }
        .card h2 .count { font-size: 12px; color: var(--green); letter-spacing: 0.4px; }
        .card h3 { font-family: var(--mono); font-size: 13px; font-weight: 600; color: var(--orange); margin-bottom: 6px; text-transform: uppercase; letter-spacing: 0.4px; }
        .hint { font-size: 12px; color: var(--muted); }
        .panel { background: var(--inset); border: 1px solid var(--line-dim); padding: 12px 14px; }
        .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
        .spread { justify-content: space-between; }
        .mt8 { margin-top: 8px; } .mt12 { margin-top: 12px; } .mt16 { margin-top: 16px; }
        .msg-error { margin-top: 10px; font-size: 12px; color: var(--red); }
        .status-line { margin-top: 10px; font-family: var(--mono); font-size: 13px; color: var(--amber); }

        /* Загрузка книги */
        .upload-area {
            border: 3px double var(--line); padding: 22px 18px; text-align: center; cursor: pointer;
            background: rgba(0, 0, 0, 0.32); transition: border-color 0.2s, background 0.2s, box-shadow 0.2s;
            box-shadow: inset 0 0 24px rgba(88, 245, 138, 0.06);
        }
        .upload-area:hover { border-color: var(--green); box-shadow: inset 0 0 30px rgba(88, 245, 138, 0.12); }
        .upload-area.drag-over { border-color: var(--amber); background: rgba(255, 210, 63, 0.07); box-shadow: inset 0 0 36px rgba(255, 210, 63, 0.16); }
        .upload-area.has-file { border-color: var(--green-dim); }
        #fileInput { display: none; }
        .upload-cta { font-family: var(--mono); color: var(--green); font-size: 16px; margin-bottom: 8px; text-shadow: 0 0 6px rgba(88, 245, 138, 0.5); }
        .file-name { font-size: 16px; color: var(--green); font-weight: 600; margin-top: 6px; word-break: break-all; text-shadow: 0 0 6px rgba(88, 245, 138, 0.35); }
        .field {
            background: rgba(0, 0, 0, 0.5); color: var(--text); border: 1px solid var(--line-dim); padding: 6px 9px;
            font-family: var(--mono); font-size: 13px;
        }
        .field:focus, .casting-select:focus, .script-text-input:focus, textarea.code:focus { outline: none; border-color: var(--green); box-shadow: 0 0 0 1px rgba(88, 245, 138, 0.3); }
        textarea.code {
            width: 100%; background: rgba(0, 0, 0, 0.55); color: var(--text); border: 1px solid var(--line-dim);
            padding: 10px; font: 13px/1.55 var(--mono); resize: vertical;
        }

        /* Кнопки в скобках */
        .btn-action-small {
            display: inline-block; font-family: var(--mono); font-size: 12.5px; color: var(--text); text-decoration: none;
            padding: 5px 10px; background: rgba(0, 0, 0, 0.45); border: 1px solid var(--line-dim); cursor: pointer;
            transition: border-color 0.2s, color 0.2s, background 0.2s;
        }
        .btn-action-small::before { content: "[ "; color: var(--amber); }
        .btn-action-small::after { content: " ]"; color: var(--amber); }
        .btn-action-small:hover:not(:disabled) { border-color: var(--amber); color: #fff; background: rgba(255, 210, 63, 0.06); }
        .btn-action-small:disabled { opacity: 0.45; cursor: not-allowed; }
        .top-cta-row { margin-top: 10px; display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
        .btn-studio-cta {
            position: relative; display: inline-flex; align-items: center; gap: 8px;
            font-family: var(--mono); font-size: 13px; font-weight: 600; letter-spacing: 0.7px;
            text-transform: uppercase; text-decoration: none; color: var(--amber);
            padding: 8px 16px;
            background: linear-gradient(90deg, rgba(255, 155, 61, 0.20) 0%, rgba(255, 210, 63, 0.12) 100%);
            border: 1px solid var(--amber);
            box-shadow: 0 0 14px rgba(255, 155, 61, 0.30), inset 0 0 12px rgba(255, 210, 63, 0.12);
            clip-path: polygon(8px 0, 100% 0, 100% calc(100% - 8px), calc(100% - 8px) 100%, 0 100%, 0 8px);
            transition: background 0.18s, color 0.18s, box-shadow 0.18s, transform 0.12s;
        }
        .btn-studio-cta .cta-tag {
            font-size: 10.5px; color: var(--orange); border-left: 1px solid rgba(255, 210, 63, 0.4);
            padding-left: 8px; letter-spacing: 0.4px;
        }
        .btn-studio-cta:hover {
            background: var(--amber); color: var(--ink);
            box-shadow: 0 0 22px rgba(255, 210, 63, 0.65);
            transform: translateY(-1px);
        }
        .btn-studio-cta:hover .cta-tag { color: var(--ink); border-left-color: rgba(2, 26, 11, 0.4); }
        .btn-studio-cta.compact { font-size: 11.5px; padding: 5px 12px; }
        .btn-action-small.btn-save-flash {
            border-color: var(--green); color: var(--green); font-weight: 700;
            background: rgba(88, 245, 138, 0.20);
            box-shadow: 0 0 16px rgba(88, 245, 138, 0.55), inset 0 0 8px rgba(88, 245, 138, 0.18);
            animation: saveBtnFlash 0.45s ease-out;
        }
        .btn-action-small.btn-save-flash::before,
        .btn-action-small.btn-save-flash::after { color: var(--green); }
        @keyframes saveBtnFlash {
            0% { transform: scale(0.95); box-shadow: 0 0 22px rgba(88, 245, 138, 0.85); }
            60% { transform: scale(1.03); }
            100% { transform: scale(1); }
        }
        @keyframes savedMsgPulse {
            0% { background: rgba(88, 245, 138, 0.28); color: #fff; padding: 2px 7px; }
            100% { background: transparent; padding: 2px 0; }
        }
        .saved-pulse { display: inline-block; font-family: var(--mono); animation: savedMsgPulse 1.1s ease-out; }
        .btn-action-small.preset-live-active {
            border-color: var(--green); color: var(--green); font-weight: 700;
            background: rgba(88, 245, 138, 0.16);
            box-shadow: 0 0 14px rgba(88, 245, 138, 0.45), inset 0 0 8px rgba(88, 245, 138, 0.12);
        }
        .btn-action-small.preset-live-active::before,
        .btn-action-small.preset-live-active::after { color: var(--green); }
        .btn-action-small.preset-live-active:hover:not(:disabled) {
            border-color: var(--green); color: #fff; background: rgba(88, 245, 138, 0.24);
            box-shadow: 0 0 18px rgba(88, 245, 138, 0.6);
        }
        .btn-play {
            font-family: var(--mono); font-size: 12px; text-transform: uppercase; letter-spacing: 0.4px;
            padding: 6px 12px; border: 1px solid var(--orange); background: rgba(255, 155, 61, 0.06); color: var(--amber);
            cursor: pointer; transition: background 0.2s, color 0.2s, box-shadow 0.2s; white-space: nowrap;
        }
        .btn-play:hover:not(:disabled) { background: var(--orange); color: var(--ink); box-shadow: 0 0 12px rgba(255, 155, 61, 0.5); }
        .btn-play:disabled { opacity: 0.45; cursor: not-allowed; }
        .btn-narrator {
            font-family: var(--mono); font-size: 12px; padding: 6px 12px; border: 1px solid var(--line); background: transparent;
            color: var(--green); cursor: pointer; transition: background 0.2s, color 0.2s; white-space: nowrap;
        }
        .btn-narrator:hover { background: var(--green-dim); color: var(--ink); }
        .btn-narrator.active { background: var(--amber); border-color: var(--amber); color: var(--ink); font-weight: 600; box-shadow: 0 0 12px rgba(255, 210, 63, 0.45); }
        .btn-x { background: transparent; border: none; color: var(--red); cursor: pointer; font-size: 15px; padding: 2px 6px; }
        .btn-x:hover { text-shadow: 0 0 8px var(--red); }
        .btn-start {
            width: 100%; padding: 15px; font-family: var(--mono); font-size: 17px; font-weight: 600; text-transform: uppercase; letter-spacing: 1px;
            background: rgba(88, 245, 138, 0.1); color: var(--green); border: 2px solid var(--green); cursor: pointer;
            text-shadow: 0 0 8px rgba(88, 245, 138, 0.6); box-shadow: inset 0 0 22px rgba(88, 245, 138, 0.15), 0 0 16px rgba(88, 245, 138, 0.15);
            transition: background 0.2s, color 0.2s;
        }
        .btn-start::before { content: "[ "; } .btn-start::after { content: " ]"; }
        .btn-start:hover:not(:disabled) { background: var(--green); color: var(--ink); text-shadow: none; }
        .btn-start:disabled { border-color: var(--line-dim); color: var(--muted); background: rgba(0, 0, 0, 0.4); text-shadow: none; box-shadow: none; cursor: not-allowed; }
        .btn-download {
            display: inline-block; margin: 8px 10px 0 0; padding: 10px 18px; font-family: var(--mono); font-weight: 600; font-size: 14px;
            text-decoration: none; color: var(--ink); background: var(--green); box-shadow: 0 0 16px rgba(88, 245, 138, 0.45);
        }
        .btn-download.m4b { background: var(--cyan); box-shadow: 0 0 16px rgba(79, 216, 255, 0.4); }
        .btn-download:hover { filter: brightness(1.1); }

        /* Переключатели */
        input[type=radio] {
            appearance: none; -webkit-appearance: none; width: 16px; height: 16px; flex-shrink: 0; cursor: pointer;
            border: 1px solid var(--green-dim); border-radius: 50%; background: rgba(0, 0, 0, 0.5); display: inline-grid; place-content: center;
        }
        input[type=radio]::before { content: ""; width: 8px; height: 8px; border-radius: 50%; transform: scale(0); transition: transform 0.15s; background: var(--green); box-shadow: 0 0 8px var(--green); }
        input[type=radio]:checked { border-color: var(--green); box-shadow: 0 0 8px rgba(88, 245, 138, 0.5); }
        input[type=radio]:checked::before { transform: scale(1); }
        .mode-label { cursor: pointer; display: flex; align-items: center; gap: 8px; font-size: 13px; }

        /* Таблицы */
        .table-wrap { overflow-x: auto; margin-top: 10px; }
        .casting-table { width: 100%; border-collapse: collapse; border: 1px solid var(--line); min-width: 520px; }
        .casting-table th, .casting-table td { padding: 9px 12px; text-align: left; border: 1px solid var(--line-dim); }
        .casting-table th {
            font-family: var(--mono); font-weight: 500; font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px;
            border-bottom: 3px double var(--line); background: rgba(0, 0, 0, 0.35);
        }
        .casting-table td.who { font-weight: 600; color: #fff; }
        .casting-table td.num { font-family: var(--mono); color: var(--amber); }
        .casting-select {
            background: rgba(0, 0, 0, 0.55); color: var(--text); border: 1px solid var(--line-dim); padding: 6px 9px;
            font-size: 13px; width: 100%; max-width: 270px;
        }
        .casting-select.small { font-size: 11px; padding: 3px; }
        .laptop-ctl { display: inline-flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-left: 6px; vertical-align: middle; }
        .laptop-ctl .btn-action-small { padding: 3px 8px; font-size: 12px; }
        #laptopMsg { font-family: var(--mono); font-size: 12px; }
        .cast-voice { display: flex; align-items: center; gap: 8px; }
        .cast-play { padding: 5px 11px; flex: none; }
        .cast-play.on { background: var(--orange); color: var(--ink); }
        .cast-player audio { width: 100%; max-width: 320px; margin-top: 6px; display: block; }
        .script-table-container { max-height: 420px; overflow: auto; border: 1px solid var(--line-dim); background: rgba(0, 0, 0, 0.45); margin-top: 10px; }
        .script-table { width: 100%; min-width: 640px; border-collapse: collapse; font-size: 13px; }
        .script-table th {
            position: sticky; top: 0; z-index: 1; background: #07190d; padding: 8px 10px; text-align: left;
            font-family: var(--mono); font-weight: 500; font-size: 12px; color: var(--muted); text-transform: uppercase; border-bottom: 1px solid var(--line);
        }
        .script-table td { padding: 6px 10px; border-bottom: 1px solid var(--line-faint); vertical-align: middle; }
        .script-table td.idx { font-family: var(--mono); color: var(--muted); }
        .spk-narr { font-weight: 600; color: var(--cyan); }
        .spk-char { font-weight: 600; color: var(--amber); }
        .script-text-input { width: 100%; background: rgba(0, 0, 0, 0.4); border: 1px solid var(--line-faint); color: var(--text); padding: 5px 8px; font-size: 13px; }

        /* Раскрывающиеся блоки */
        details.fold { margin-top: 16px; border: 1px solid var(--line-dim); background: rgba(0, 0, 0, 0.3); padding: 10px 14px; }
        details.fold > summary { cursor: pointer; user-select: none; list-style: none; font-family: var(--mono); font-size: 13.5px; color: var(--cyan); }
        details.fold > summary::-webkit-details-marker { display: none; }
        details.fold > summary::before { content: "\\25B8  [ "; color: var(--cyan); }
        details.fold[open] > summary::before { content: "\\25BE  [ "; }
        details.fold > summary::after { content: " ]"; }
        details.fold > summary:hover { text-shadow: 0 0 8px rgba(79, 216, 255, 0.6); }
        details.fold p { margin: 8px 0; }

        /* Бейджи */
        .badge-gender, .badge-engine { font-family: var(--mono); font-size: 11px; font-weight: 500; padding: 1px 7px; border: 1px solid; white-space: nowrap; }
        .badge-gender.male { color: var(--cyan); border-color: rgba(79, 216, 255, 0.45); background: rgba(79, 216, 255, 0.08); }
        .badge-gender.female { color: #ff8fc4; border-color: rgba(255, 143, 196, 0.45); background: rgba(255, 143, 196, 0.08); }
        .badge-engine.silero { color: var(--green); border-color: rgba(88, 245, 138, 0.45); background: rgba(88, 245, 138, 0.08); }
        .badge-engine.silero_cis { color: var(--violet); border-color: rgba(201, 139, 255, 0.45); background: rgba(201, 139, 255, 0.08); }
        .badge-engine.espeech_ref { color: #c6f24e; border-color: rgba(198, 242, 78, 0.45); background: rgba(198, 242, 78, 0.08); }
        .badge-engine.fx { color: #c6f24e; border-color: rgba(198, 242, 78, 0.45); background: rgba(198, 242, 78, 0.08); }
        .voice-id-tag { font-family: var(--mono); font-size: 10.5px; color: var(--muted); background: rgba(0, 0, 0, 0.4); padding: 1px 5px; }

        /* Каталог голосов */
        .narrator-banner { border-left: 4px solid var(--amber); background: rgba(255, 210, 63, 0.05); border-top: 1px solid var(--line-dim); border-right: 1px solid var(--line-dim); border-bottom: 1px solid var(--line-dim); padding: 10px 14px; margin-bottom: 14px; }
        .narrator-banner strong { color: var(--amber); font-size: 15px; margin-left: 4px; }
        .engine-group { margin-bottom: 18px; }
        .engine-group-header {
            display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; cursor: pointer; list-style: none;
            padding: 8px 12px; margin-bottom: 10px; background: rgba(0, 0, 0, 0.45); border: 1px solid var(--line-dim); border-left: 4px solid var(--green);
        }
        .engine-group-header.silero_cis { border-left-color: var(--violet); }
        .engine-group-header.fantasy { border-left-color: #c6f24e; }
        .engine-group-header.narrators { border-left-color: var(--amber); }
        .engine-group-header.wh40k { border-left-color: var(--cyan); }
        .engine-group-header.witcher { border-left-color: #c6f24e; }
        .engine-group-header.orks { border-left-color: #7cd947; }
        .engine-group-header.robots { border-left-color: #82b8ff; }
        .engine-group-header.elders_witches { border-left-color: #e09bff; }
        .engine-group-header.monsters { border-left-color: var(--red); }
        .engine-group-header.custom { border-left-color: var(--orange); }

        /* Фильтр подгрупп голосов и отметки занятых */
        .voice-filter-bar { background: var(--inset); border: 1px solid var(--line-dim); padding: 10px 12px; margin: 10px 0 12px; }
        .filter-top-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
        .sg-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
        .sg-chip {
            font-family: var(--mono); font-size: 11.5px; padding: 4px 9px; cursor: pointer;
            border: 1px solid var(--line-faint); background: rgba(0, 0, 0, 0.4); color: var(--muted);
            opacity: 0.65; transition: border-color 0.15s, color 0.15s, background 0.15s, opacity 0.15s;
        }
        .sg-chip:hover { border-color: var(--line); opacity: 0.95; }
        .sg-chip.on {
            border-color: var(--green); color: var(--green); background: rgba(88, 245, 138, 0.1);
            opacity: 1;
        }
        .sg-cnt { opacity: 0.75; font-size: 10.5px; }
        .hide-used-label {
            cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
            font-size: 12px; font-family: var(--mono); color: var(--amber); margin-left: 4px;
        }
        .cast-dup-summary { font-family: var(--mono); font-size: 12px; margin-left: auto; }
        .cast-dup-summary.ok { color: var(--green); }
        .cast-dup-summary.warn { color: var(--amber); }
        .casting-select.is-dup { border-color: var(--amber); box-shadow: 0 0 0 1px rgba(255, 210, 63, 0.35); }
        .cast-dup-wrap { margin-top: 4px; font-family: var(--mono); font-size: 11.5px; display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
        .cast-dup-badge { color: var(--amber); background: rgba(255, 210, 63, 0.1); border: 1px solid rgba(255, 210, 63, 0.4); padding: 1px 6px; }
        .cast-save-ok { color: var(--green); }
        .badge-used-in-book {
            font-family: var(--mono); font-size: 10.5px; color: var(--amber);
            border: 1px solid rgba(255, 210, 63, 0.45); background: rgba(255, 210, 63, 0.08);
            padding: 1px 6px; white-space: nowrap;
        }

        /* Управление сохранёнными сериями */
        .series-manage { margin-top: 10px; padding: 8px 12px; }
        .series-row {
            display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
            padding: 6px 8px; margin-top: 6px; background: rgba(0, 0, 0, 0.32); border: 1px solid var(--line-faint);
        }
        .series-meta { font-family: var(--mono); font-size: 11.5px; color: var(--muted); }
        .btn-danger-small {
            font-family: var(--mono); font-size: 11.5px; color: var(--red); padding: 4px 8px;
            background: rgba(255, 92, 92, 0.06); border: 1px solid rgba(255, 92, 92, 0.45); cursor: pointer;
            transition: border-color 0.15s, background 0.15s;
        }
        .btn-danger-small:hover:not(:disabled) { border-color: var(--red); background: rgba(255, 92, 92, 0.16); }
        .btn-danger-small:disabled { opacity: 0.45; cursor: not-allowed; }

        /* Отключение категории голосов целиком */
        .sg-cat-toggle { margin-right: 4px; width: 20px; height: 20px; }
        .engine-group.cat-disabled > summary.engine-group-header { opacity: 0.52; filter: grayscale(0.35); }
        .engine-group.cat-locked > summary.engine-group-header { opacity: 0.40; filter: grayscale(0.70); }
        .engine-group.cat-locked .sg-cat-toggle,
        .engine-group.cat-locked .voice-toggle,
        .engine-group.cat-locked .btn-narrator { opacity: 0.35; cursor: not-allowed; }
        .badge-cat-off {
            font-family: var(--mono); font-size: 10.5px; color: var(--red);
            border: 1px solid rgba(255, 92, 92, 0.45); background: rgba(255, 92, 92, 0.08);
            padding: 1px 6px; white-space: nowrap;
        }

        /* Этап 2: допуски ролей и превью реальных реплик персонажа */
        .badge-role {
            display: inline-block; margin-left: 6px; font-family: var(--mono); font-size: 10.5px;
            color: var(--cyan); border: 1px solid rgba(79, 216, 255, 0.45); background: rgba(79, 216, 255, 0.08);
            padding: 1px 5px; vertical-align: middle; font-weight: 500;
        }
        .cast-line-play { font-size: 11px; padding: 5px 8px; flex: none; transition: all 0.2s; }
        .cast-line-play.busy {
            border-color: var(--green); color: var(--green); background: rgba(88, 245, 138, 0.18);
            box-shadow: 0 0 12px rgba(88, 245, 138, 0.45), inset 0 0 6px rgba(88, 245, 138, 0.16);
            font-weight: 700; animation: synthPulse 1.3s ease-in-out infinite;
        }
        .cast-line-play.queued {
            border-color: var(--amber); color: var(--amber); background: rgba(255, 210, 63, 0.14);
            box-shadow: 0 0 8px rgba(255, 210, 63, 0.30); font-weight: 600;
        }
        .cast-line-play.ready {
            border-color: var(--green-dim); color: var(--green); background: rgba(88, 245, 138, 0.10);
        }
        @keyframes synthPulse {
            0%, 100% { box-shadow: 0 0 8px rgba(88, 245, 138, 0.35), inset 0 0 4px rgba(88, 245, 138, 0.10); }
            50% { box-shadow: 0 0 16px rgba(88, 245, 138, 0.65), inset 0 0 10px rgba(88, 245, 138, 0.24); }
        }
        @keyframes termScan {
            0% { transform: translateX(-100%); }
            100% { transform: translateX(220%); }
        }
        .cast-line-next { font-size: 12px; padding: 4px 7px; flex: none; }
        .cast-line-next::before, .cast-line-next::after { content: ""; }
        .preview-term {
            position: relative; overflow: hidden; margin-top: 6px; padding: 7px 10px;
            border: 1px solid var(--line); background: linear-gradient(180deg, rgba(2, 20, 9, 0.94), rgba(1, 10, 4, 0.98));
            box-shadow: inset 0 0 16px rgba(88, 245, 138, 0.10); font-family: var(--mono); font-size: 11px;
        }
        .preview-term::after {
            content: ""; position: absolute; top: 0; bottom: 0; left: 0; width: 42%; pointer-events: none;
            background: linear-gradient(90deg, transparent, rgba(88, 245, 138, 0.10), transparent);
            animation: termScan 2.2s linear infinite;
        }
        .preview-term.is-queued { border-color: rgba(255, 210, 63, 0.55); box-shadow: inset 0 0 12px rgba(255, 210, 63, 0.08); }
        .preview-term.is-queued::after { animation: none; opacity: 0; }
        .preview-term-head { color: var(--green); display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; }
        .preview-term.is-queued .preview-term-head { color: var(--amber); }
        .preview-term-bar { color: var(--green-dim); margin-top: 4px; letter-spacing: 0.5px; white-space: pre; }
        .preview-term.is-queued .preview-term-bar { color: var(--muted); }
        .preview-term-blk { display: inline-block; animation: blink 0.9s steps(1) infinite; color: var(--green); }
        .preview-meta { font-family: var(--mono); font-size: 11px; color: var(--muted); margin-top: 4px; }
        .preview-meta.ok { color: var(--green); }
        .preview-quote { font-size: 12px; color: var(--text); margin-top: 3px; font-style: italic; opacity: 0.9; }
        .preview-fallback { font-family: var(--mono); font-size: 11px; color: var(--amber); margin-top: 3px; }
        .cast-sample-box { margin-top: 6px; }
        .preview-card {
            margin-top: 6px; padding: 8px 10px; border: 1px solid var(--line-dim);
            background: linear-gradient(180deg, rgba(3, 18, 9, 0.92), rgba(1, 10, 5, 0.96));
            box-shadow: inset 0 0 14px rgba(88, 245, 138, 0.06);
        }
        .cyber-audio {
            display: flex; align-items: center; gap: 8px; padding: 5px 8px;
            border: 1px solid var(--line); background: rgba(0, 0, 0, 0.62);
            font-family: var(--mono); font-size: 11.5px; max-width: 420px;
        }
        .cyber-audio.full { max-width: 100%; margin-top: 8px; }
        .cyber-audio-btn {
            flex: none; font-family: var(--mono); font-size: 11.5px; font-weight: 600;
            padding: 3px 9px; border: 1px solid var(--green); color: var(--green);
            background: rgba(88, 245, 138, 0.12); cursor: pointer; white-space: nowrap;
            transition: background 0.15s, color 0.15s, box-shadow 0.15s;
        }
        .cyber-audio-btn:hover { background: var(--green); color: var(--ink); box-shadow: 0 0 10px rgba(88, 245, 138, 0.45); }
        .cyber-audio-btn.playing { border-color: var(--amber); color: var(--amber); background: rgba(255, 210, 63, 0.16); }
        .cyber-audio-btn.playing:hover { background: var(--amber); color: var(--ink); }
        .cyber-seek {
            flex: 1; min-width: 70px; height: 10px; background: rgba(88, 245, 138, 0.10);
            border: 1px solid var(--line-dim); cursor: pointer; position: relative; overflow: hidden;
        }
        .cyber-seek-fill {
            height: 100%; width: 0%; background: linear-gradient(90deg, var(--green-dim), var(--green));
            box-shadow: 0 0 8px rgba(88, 245, 138, 0.55); pointer-events: none;
        }
        .cyber-time { flex: none; color: var(--text); font-size: 11px; min-width: 72px; text-align: right; }
        .cyber-audio.err { border-color: var(--red); }
        .cyber-audio.err .cyber-time { color: var(--red); }
        .preview-lines-bar {
            display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 7px;
            font-family: var(--mono); font-size: 11px;
        }
        .preview-line-num {
            font-family: var(--mono); font-size: 11px; padding: 2px 7px; cursor: pointer;
            border: 1px solid var(--line-dim); background: rgba(0, 0, 0, 0.45); color: var(--muted);
            transition: all 0.15s;
        }
        .preview-line-num:hover { border-color: var(--amber); color: #fff; }
        .preview-line-num.cached { border-color: var(--line); color: var(--green-dim); }
        .preview-line-num.active {
            border-color: var(--green); color: var(--green); background: rgba(88, 245, 138, 0.16); font-weight: 700;
        }
        .preview-next-btn {
            font-family: var(--mono); font-size: 11px; padding: 2px 8px; cursor: pointer;
            border: 1px solid rgba(79, 216, 255, 0.5); background: rgba(79, 216, 255, 0.08); color: var(--cyan);
            transition: all 0.15s;
        }
        .preview-next-btn:hover { border-color: var(--cyan); background: rgba(79, 216, 255, 0.2); color: #fff; }
        .voice-roles-row { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; margin-top: 5px; }
        .roles-label { font-family: var(--mono); font-size: 10.5px; color: var(--muted); margin-right: 2px; }
        .role-chip {
            font-family: var(--mono); font-size: 10.5px; padding: 2px 6px; cursor: pointer;
            border: 1px solid var(--line-faint); background: rgba(0, 0, 0, 0.45); color: var(--muted);
            opacity: 0.65; transition: all 0.15s;
        }
        .role-chip:hover { border-color: var(--line); opacity: 1; }
        .role-chip.on {
            border-color: var(--cyan); color: var(--cyan); background: rgba(79, 216, 255, 0.12);
            opacity: 1;
        }
        .roles-manual-tag {
            font-family: var(--mono); font-size: 10.5px; color: var(--amber);
            border: 1px solid rgba(255, 210, 63, 0.4); background: rgba(255, 210, 63, 0.08);
            padding: 1px 5px;
        }
        .badge-tag { display: inline-block; padding: 1px 6px; font-size: 10.5px; border-radius: 3px; border: 1px solid rgba(94, 234, 212, 0.35); color: #99f6e4; background: rgba(20, 184, 166, 0.10); }
        .meta-tag-chip[data-tag="светлый"].on { border-color: #58f58a; color: #58f58a; background: rgba(88, 245, 138, 0.16); }
        .meta-tag-chip[data-tag="нейтральный"].on { border-color: #93c5fd; color: #bfdbfe; background: rgba(96, 165, 250, 0.16); }
        .meta-tag-chip[data-tag="тёмный"].on { border-color: #f87171; color: #fecaca; background: rgba(239, 68, 68, 0.18); }
        .tag-layer-sep { font-family: var(--mono); font-size: 10px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--green); border-top: 1px solid var(--line-dim); padding-top: 5px; margin-top: 6px; margin-bottom: 4px; opacity: 0.9; }
        .meta-tag-chip.limit-reached { opacity: 0.35; }
        .meta-tag-chip.is-primary { border-color: var(--amber) !important; color: var(--amber) !important; background: rgba(255, 210, 63, 0.20) !important; font-weight: 700; }
        .meta-tag-chip.is-primary::before { content: "★ "; }
        .badge-tag.primary-arch { border-color: var(--amber); color: var(--amber); background: rgba(255, 210, 63, 0.14); font-weight: 700; }
        .tag-counter { font-family: var(--mono); font-size: 10px; color: var(--muted); margin-left: 6px; text-transform: none; letter-spacing: 0; }
        .tag-counter.full { color: var(--amber); font-weight: 700; }
        .voice-toggle.manual { cursor: default; border-color: var(--line-dim); }
        .voice-toggle.manual::after { content: "\\270B"; font-size: 12px; position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); }
        summary.engine-group-header::-webkit-details-marker { display: none; }
        .engine-group-title { font-family: var(--mono); font-weight: 600; font-size: 13px; color: #fff; display: flex; align-items: center; gap: 8px; text-transform: uppercase; }
        .engine-group-desc { font-size: 11.5px; color: var(--muted); }
        .voice-item {
            display: flex; align-items: center; gap: 12px; padding: 10px 14px; margin-bottom: 8px;
            background: rgba(0, 0, 0, 0.32); border: 1px solid var(--line-faint); transition: border-color 0.2s, background 0.2s;
        }
        .voice-item:hover { border-color: var(--line); background: rgba(88, 245, 138, 0.04); }
        .voice-item.disabled { opacity: 0.42; }
        .voice-toggle { width: 22px; height: 22px; flex-shrink: 0; border: 1px solid var(--green-dim); background: rgba(0, 0, 0, 0.5); cursor: pointer; position: relative; transition: all 0.2s; }
        .voice-toggle.on { background: var(--green); border-color: var(--green); box-shadow: 0 0 10px rgba(88, 245, 138, 0.55); }
        .voice-toggle.on::after { content: "\\2713"; color: var(--ink); font-size: 14px; font-weight: 700; position: absolute; top: 50%; left: 50%; transform: translate(-50%, -50%); }
        .voice-info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 2px; }
        .voice-header-row { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
        .voice-name { font-size: 15px; font-weight: 600; color: #fff; }
        .voice-desc { font-size: 12px; color: var(--muted); margin-top: 2px; }
        .voice-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; flex-wrap: wrap; justify-content: flex-end; }

        /* Отбивки, формат, скорость */
        .jingle-item {
            display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 14px; margin-bottom: 8px;
            background: rgba(0, 0, 0, 0.32); border: 1px solid var(--line-dim);
        }
        .jingle-item:has(input:checked) { border-color: var(--line); box-shadow: inset 0 0 18px rgba(88, 245, 138, 0.08); }
        .jingle-item label { cursor: pointer; display: flex; align-items: center; gap: 12px; }
        .jingle-item .j-name { color: #fff; font-weight: 600; }
        .jingle-menu > summary b { color: var(--amber); font-weight: 600; }
        .jingle-menu .jingle-item:last-of-type { margin-bottom: 4px; }
        .jingle-actions { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
        .badge-custom-jingle {
            font-family: var(--mono); font-size: 10px; color: var(--cyan);
            border: 1px solid rgba(79, 216, 255, 0.45); background: rgba(79, 216, 255, 0.08);
            padding: 1px 5px; margin-left: 6px; font-weight: 500; vertical-align: middle;
        }
        .jingle-add-box {
            margin-top: 12px; padding: 10px 12px; background: rgba(0, 0, 0, 0.42);
            border: 1px dashed var(--line-dim);
        }
        .format-radio-label {
            display: flex; align-items: center; gap: 12px; padding: 10px 14px; cursor: pointer;
            background: rgba(0, 0, 0, 0.32); border: 1px solid var(--line-dim); transition: border-color 0.2s;
        }
        .format-radio-label:hover, .format-radio-label:has(input:checked) { border-color: var(--line); }
        .speed-box { margin-top: 18px; padding: 12px 14px; background: rgba(0, 0, 0, 0.32); border: 1px solid var(--line-dim); }
        .speed-head { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 6px; }
        .speed-head b { font-family: var(--mono); text-transform: uppercase; letter-spacing: 0.4px; font-weight: 500; }
        .speed-value { font-family: var(--mono); color: var(--amber); font-weight: 600; }
        .speed-box input[type=range] { width: 100%; accent-color: var(--green); margin: 12px 0 2px; }
        .speed-ticks { position: relative; height: 16px; color: var(--muted); font-family: var(--mono); font-size: 11px; }
        .speed-ticks span { position: absolute; top: 0; white-space: nowrap; }
        .speed-ticks .tick-one { transform: translateX(-50%); color: var(--green-dim); }
        .speed-actions { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
        audio { width: 100%; margin-top: 8px; filter: hue-rotate(80deg) saturate(0.9); }

        /* Прогресс */
        .progress-bar-outer { background: rgba(0, 0, 0, 0.55); border: 1px solid var(--line); height: 20px; overflow: hidden; margin: 14px 0; padding: 2px; }
        .progress-bar-inner {
            height: 100%; width: 0%; transition: width 0.4s ease; box-shadow: 0 0 10px rgba(88, 245, 138, 0.6);
            background: repeating-linear-gradient(90deg, var(--green) 0 10px, var(--green-dim) 10px 12px);
        }
        .log-box {
            background: rgba(0, 0, 0, 0.6); border: 1px solid var(--line-dim); padding: 12px 14px; max-height: 250px; overflow-y: auto;
            font-family: var(--mono); font-size: 12px; color: var(--green-dim); line-height: 1.55;
        }
        .log-line { margin-bottom: 2px; }
        .log-line::before { content: "> "; color: var(--line); }
        .log-line.highlight { color: var(--green); font-weight: 600; text-shadow: 0 0 6px rgba(88, 245, 138, 0.5); }
        .log-line.error { color: var(--red); }
        .status-badge { display: inline-block; padding: 2px 8px; font-family: var(--mono); font-size: 11px; font-weight: 600; letter-spacing: 0.4px; }
        .status-running { background: var(--amber); color: var(--ink); box-shadow: 0 0 10px rgba(255, 210, 63, 0.5); }
        .status-idle { background: rgba(0, 0, 0, 0.5); color: var(--muted); border: 1px solid var(--line-dim); }
        .run-banner {
            position: sticky; top: 0; z-index: 20; display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
            margin: 0 0 16px; padding: 10px 14px; background: rgba(20, 16, 0, 0.92); border: 1px solid var(--amber);
            color: var(--amber); font-family: var(--mono); font-size: 13px; text-decoration: none;
            box-shadow: 0 0 12px rgba(255, 210, 63, 0.35);
        }
        .run-banner b { color: var(--text, #e8ffe8); font-weight: 600; }
        .run-banner .run-go { margin-left: auto; text-decoration: underline; }
        .run-dot { width: 9px; height: 9px; border-radius: 50%; background: var(--amber); animation: runPulse 1.4s ease-in-out infinite; }
        @keyframes runPulse { 50% { opacity: 0.25; } }
        .done-title { color: var(--green); margin: 4px 0 6px; }
        .help-toggle {
            display: inline-flex; align-items: center; justify-content: center;
            width: 16px; height: 16px; border-radius: 50%; margin-left: 5px;
            font-family: var(--mono); font-size: 10px; font-weight: 700; cursor: pointer;
            border: 1px solid var(--line-dim); background: rgba(0,0,0,0.45); color: var(--cyan);
            vertical-align: middle; padding: 0;
        }
        .help-toggle:hover, .help-toggle.open { border-color: var(--cyan); background: rgba(79, 216, 255, 0.18); color: #fff; }
        .axis-help-box {
            display: none; margin: 4px 0 6px; padding: 6px 9px; font-size: 11px; line-height: 1.45;
            background: rgba(6, 24, 28, 0.92); border: 1px solid rgba(79, 216, 255, 0.4); color: #d3e9f2;
        }
        .axis-help-box.open { display: block; }
        .axis-help-box ul { margin: 4px 0 0 15px; padding: 0; }
        .axis-help-box li { margin-bottom: 2px; }
        .badge-takes { font-family: var(--mono); font-size: 10.5px; padding: 1px 6px; border: 1px solid rgba(88,245,138,0.55); color: var(--green); background: rgba(88,245,138,0.12); }
        .gender-filter-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; padding: 7px 10px; border: 1px solid var(--line-dim); background: rgba(0, 0, 0, 0.34); }
        .gender-check-btn { display: inline-flex; align-items: center; gap: 6px; font-family: var(--mono); font-size: 12px; padding: 4px 10px; cursor: pointer; border: 1px solid var(--green); background: rgba(88, 245, 138, 0.10); color: var(--text); transition: all 0.15s ease; }
        .gender-check-btn:hover { background: rgba(88, 245, 138, 0.18); }
        .gender-check-btn .g-box { display: inline-flex; align-items: center; justify-content: center; width: 15px; height: 15px; border: 1px solid var(--green); background: var(--green); color: var(--ink); font-size: 11px; font-weight: 700; line-height: 1; }
        .gender-check-btn.off { border-color: var(--line-dim); background: rgba(0, 0, 0, 0.45); color: var(--muted); opacity: 0.72; }
        .gender-check-btn.off .g-box { border-color: var(--line-dim); background: transparent; color: transparent; }
        .gender-check-btn .g-off-tag { display: none; font-size: 10px; padding: 0 4px; border: 1px solid rgba(248, 113, 113, 0.55); color: #f87171; }
        .gender-check-btn.off .g-off-tag { display: inline-block; }
        .gender-check-btn.compact { font-size: 11px; padding: 2px 7px; }
        .voice-item.gender-hidden, .voice-player-wrap.gender-hidden { display: none !important; }
        .meta-tag-chip[data-tag="комизм допустим"].on, .meta-tag-chip[data-tag="только комедия"].on { border-color: #fbbf24; color: #fde68a; background: rgba(245, 158, 11, 0.18); }
        .foot { position: relative; z-index: 1; max-width: 980px; margin: 6px auto 0; font-family: var(--mono); font-size: 11px; color: var(--line); text-align: center; letter-spacing: 0.5px; }

        ::-webkit-scrollbar { width: 10px; height: 10px; }
        ::-webkit-scrollbar-track { background: rgba(0, 0, 0, 0.4); }
        ::-webkit-scrollbar-thumb { background: var(--line-dim); border: 2px solid rgba(0, 0, 0, 0.4); }
        ::-webkit-scrollbar-thumb:hover { background: var(--line); }

        @media (max-width: 720px) {
            .top { flex-direction: column; }
            .sys { text-align: left; white-space: normal; display: flex; flex-wrap: wrap; gap: 2px 14px; }
            .sys .granted { margin-top: 0; width: 100%; }
            h1 { font-size: 21px; }
            .logo { width: 44px; height: 44px; }
            .subtitle { font-size: 11px; }
            .card { padding: 18px 16px; --cut: 10px; }
            .voice-item { flex-wrap: wrap; }
            .voice-actions { width: 100%; justify-content: flex-start; margin-left: 34px; }
            .jingle-item { flex-wrap: wrap; }
        }
        @media (prefers-reduced-motion: reduce) {
            .cursor { animation: none; }
            * { transition: none !important; }
        }
    </style>
</head>
<body>
    <canvas id="matrix" aria-hidden="true"></canvas>
    <div class="container">
        <header class="top">
            <div class="brand">
                <img class="logo" src="/favicon.svg" alt="" width="54" height="54">
                <div>
                    <h1><span class="name">{{ project_title }}</span> v{{ version }} <span class="edition">[CYBER-EDITION]</span></h1>
                    <p class="subtitle">STUDIO VOICE OVER // CASTING ENGINE &amp; SCRIPT EDITOR // QWEN + ESPEECH<span class="cursor">_</span></p>
                    <div class="top-cta-row">
                        <a href="/voice_studio" class="btn-studio-cta">🎙 Студия голосов <span class="cta-tag">Добавить голоса →</span></a>
                    </div>
                </div>
            </div>
            <div class="sys" id="sysPanel">
                <div>ПАМЯТЬ: <b id="sysMem">...</b></div>
                <div>ЗАГРУЗКА CPU: <b id="sysCpu">...</b></div>
                <div>IP: <b id="sysIp">{{ host_ip }}</b></div>
                <div>QWEN: <b id="sysLlm">...</b></div>
                <div class="granted">«ACCESS GRANTED» <span>SYS OP: ACTIVE</span></div>
            </div>
        </header>

        <!-- Идёт озвучка: видно сразу при открытии страницы, прогресс в самом низу -->
        <a class="run-banner" id="runBanner" href="#progressCard" style="{{ '' if is_running else 'display:none' }}">
            <span class="run-dot"></span>Идёт озвучка: <b id="runBannerText">{{ current_stage }}</b><span class="run-go">к прогрессу ↓</span>
        </a>

        <!-- 1. Загрузка книги -->
        <div class="card">
            <h2><span>1. Загрузка книги <i>/ Load book</i></span></h2>
            <div id="uploadArea" class="upload-area {{ 'has-file' if file_name }}" onclick="document.getElementById('fileInput').click()">
                <input type="file" id="fileInput" accept=".fb2,.epub,.txt,.rtf,.doc,.docx,.html,.htm,.zip" onchange="uploadFile(this)">
                {% if file_name %}
                    <div class="upload-cta">[ Выберите файл ]</div>
                    <div>Книга загружена и разобрана:</div>
                    <div class="file-name">📘 {{ file_name }}</div>
                    <div class="hint mt8">Нажми или перетащи сюда файл, чтобы загрузить другую книгу</div>
                {% else %}
                    <div class="upload-cta">[ Выберите или перетащите файл книги ]</div>
                    <div class="hint">Поддерживаются: FB2, EPUB, TXT, RTF, DOC, DOCX, HTML и ZIP-архив с книгой (как отдаёт royallib). Кодировка определяется сама.</div>
                {% endif %}
            </div>
            <div id="analysisStatus" class="status-line" style="{{ '' if is_analyzing else 'display:none;' }}">
                ⏳ Разметка книги...
            </div>
            {% if error and not is_running %}
            <div class="msg-error">{{ error }}</div>
            {% endif %}
            {% if (import_note and file_name) or (file_name and not is_running and not is_analyzing) %}
            <div class="row spread mt12">
                <span class="hint">{% if import_note and file_name %}ℹ️ {{ import_note }}{% endif %}</span>
                {% if file_name and not is_running and not is_analyzing %}
                <button class="btn-action-small" onclick="resetBook()">Новая книга (сбросить текущую)</button>
                {% endif %}
            </div>
            {% endif %}
            <div class="panel mt16">
                <div class="row">
                    <b>📚 Серия книг:</b>
                    <input id="seriesInput" class="field" list="seriesList" value="{{ series_input }}" placeholder="определить по книге" style="flex: 1; min-width: 180px;">
                    <datalist id="seriesList">{% for s in series_all %}<option value="{{ s.name }}">{{ s.characters }} персонажей, книг: {{ s.books }}</option>{% endfor %}</datalist>
                    <button type="button" class="btn-action-small" id="btnSaveSeries" onclick="setSeries(true)">Запомнить</button>
                    <button type="button" class="btn-danger-small" id="btnDeleteSeries" onclick="deleteSelectedSeries()" title="Удалить конфиг выбранной серии (голоса персонажей и словарь ударений)">✕ Удалить</button>
                    <span id="seriesSaved" style="font-size: 12px; color: var(--green);"></span>
                </div>
                <div class="hint mt8">
                    У книг одной серии общие персонажи и голоса: Ариман звучит одинаково во всех рассказах.
                    Пусто: серия берётся из FB2 или из названия «Серия: книга». Можно задать до загрузки книги
                    или нажать «Запомнить» после ручной настройки ролей - текущие голоса сразу сохранятся в серию.
                    {% if book_series %}<span id="bookSeriesInfo"><br>Текущая книга в серии <b style="color: var(--cyan)">«{{ book_series }}»</b>: смена голоса в кастинге запоминается для всей серии.</span>{% endif %}
                </div>
                <details class="fold series-manage" id="seriesManage">
                    <summary>🗂 Сохранённые серии (<span id="seriesCount">{{ series_all|length }}</span>) - выбрать или удалить</summary>
                    <div id="seriesManageList">
                        {% if series_all %}
                        {% for s in series_all %}
                        <div class="series-row" data-slug="{{ s.slug }}" data-name="{{ s.name }}">
                            <div>
                                <b style="color: #fff;">{{ s.name }}</b>
                                <span class="series-meta">({{ s.characters }} перс., книг: {{ s.books }}{% if s.has_stress %}, словарь ударений{% endif %})</span>
                            </div>
                            <div class="row" style="gap: 6px;">
                                <button type="button" class="btn-action-small" onclick="pickSeries(this)">Выбрать</button>
                                <button type="button" class="btn-danger-small" onclick="deleteSeriesItem(this)">✕ Удалить</button>
                            </div>
                        </div>
                        {% endfor %}
                        {% else %}
                        <div class="hint mt8">Сохранённых серий пока нет.</div>
                        {% endif %}
                    </div>
                </details>
                <div class="row mt12">
                    <b>🌌 Вселенная:</b>
                    <select id="universeSelect" class="field" onchange="setUniverse()" style="flex: 1; min-width: 180px;">
                        <option value=""{% if not universe_choice %} selected{% endif %}>определить по книге</option>
                        {% for u in universes_all %}<option value="{{ u.name }}"{% if universe_choice == u.name %} selected{% endif %}>{{ u.title }}</option>{% endfor %}
                        <option value="none"{% if universe_choice == 'none' %} selected{% endif %}>без вселенной</option>
                    </select>
                    <span id="universeSaved" style="font-size: 12px; color: var(--green);"></span>
                </div>
                <div class="hint mt8">
                    Словарь ударений и правила чтения мира (Warhammer 40 000: «Истваан V» читается «Истваан пять»).
                    Вселенная узнаётся по серии и по терминам в тексте; короткий рассказ без серии может не узнаться, тогда выбери её здесь.
                    Выбор запоминается для следующих книг, верни «определить по книге», когда пойдут книги другого мира.
                    {% if file_name %}<br>Текущая книга: {% if book_universe %}<b style="color: var(--cyan)">{{ book_universe }}</b>{% else %}<b>вселенная не определилась</b>{% endif %}
                    {% if not universe_choice %}(по книге){% else %}(выбрано вручную){% endif %}.{% endif %}
                </div>
            </div>
        </div>

        <!-- 2. Кастинг персонажей и сценарий (появляется, когда книга разобрана) -->
        {% if script %}
        <div class="card" id="scriptCard">
            <h2>
                <span>🎭 2. Кастинг персонажей и сценарий <i>/ Casting</i></span>
                <span class="count">{{ script|length }} фрагментов / {{ characters|length }} персонажей</span>
            </h2>

            <div class="panel row spread" style="margin-bottom: 16px;">
                <div class="row" style="gap: 16px;">
                    <b style="font-size: 13px;">Режим анализа диалогов:</b>
                    <label class="mode-label">
                        <input type="radio" name="analysisMode" value="hybrid" {{ 'checked' if analysis_mode == 'hybrid' }} onchange="setAnalysisMode('hybrid')">
                        <span>🧠 Парсер + Qwen (ИИ на сервере, точнее)</span>
                    </label>
                    <label class="mode-label">
                        <input type="radio" name="analysisMode" value="heuristic" {{ 'checked' if analysis_mode == 'heuristic' }} onchange="setAnalysisMode('heuristic')">
                        <span>⚡ Только парсер (быстро)</span>
                    </label>
                </div>
                <button class="btn-action-small" onclick="reanalyzeBook()" id="btnReanalyze">🔄 Переразметить</button>
            </div>

            <h3>Кастинг голосов для персонажей:</h3>
            <p class="hint">Смена голоса в таблице мгновенно переназначает диктора для ВСЕХ реплик этого персонажа в книге.</p>

            <div class="voice-filter-bar">
                <div class="filter-top-row">
                    <b style="font-size: 12.5px; font-family: var(--mono);">Фильтр групп голосов:</b>
                    <button type="button" class="btn-action-small" onclick="setSubgroupPreset('all')">Все</button>
                    <button type="button" class="btn-action-small" onclick="setSubgroupPreset('base')">Только базовые</button>
                    <button type="button" class="btn-action-small" onclick="setSubgroupPreset('fantasy')">Только фэнтези</button>
                    <label class="hide-used-label" title="Убрать из выпадающих списков голоса, уже назначенные другим персонажам или рассказчику">
                        <input type="checkbox" id="hideUsedVoices" onchange="toggleHideUsed(this.checked)">
                        <span>Скрыть занятые</span>
                    </label>
                    <span id="castDupSummary" class="cast-dup-summary"></span>
                </div>
                <div class="row" style="gap: 6px; align-items: center; flex-wrap: wrap; margin: 6px 0;">
                    <span style="font-size: 11.5px; font-family: var(--mono); color: var(--muted);">Пол в списках:</span>
                    <button type="button" class="gender-check-btn compact" data-gender-filter="male" onclick="toggleGenderFilter('male')" title="Показать / скрыть мужские голоса во всех каталогах и выпадающих списках">
                        <span class="g-box">✓</span><span>👨 Мужские (<span data-gcnt="male">0</span>)</span><span class="g-off-tag">ВЫКЛ</span>
                    </button>
                    <button type="button" class="gender-check-btn compact" data-gender-filter="female" onclick="toggleGenderFilter('female')" title="Показать / скрыть женские голоса во всех каталогах и выпадающих списках">
                        <span class="g-box">✓</span><span>👩 Женские (<span data-gcnt="female">0</span>)</span><span class="g-off-tag">ВЫКЛ</span>
                    </button>
                    <button type="button" class="gender-check-btn compact" data-gender-filter="neutral" onclick="toggleGenderFilter('neutral')" title="Показать / скрыть средние / нейтральные голоса во всех каталогах и выпадающих списках">
                        <span class="g-box">✓</span><span>⚪ Средние (<span data-gcnt="neutral">0</span>)</span><span class="g-off-tag">ВЫКЛ</span>
                    </button>
                </div>
                <div class="sg-chips" id="subgroupChips">
                    {% for sgid, sginfo in voice_subgroups.items() if subgroup_voices[sgid] %}
                    <button type="button" class="sg-chip on" data-sg="{{ sgid }}" onclick="toggleSubgroup('{{ sgid }}')" title="{{ sginfo.desc }}">
                        {{ sginfo.short }} <span class="sg-cnt">({{ subgroup_voices[sgid]|length }})</span>
                    </button>
                    {% endfor %}
                </div>
            </div>

            <div class="table-wrap">
            <table class="casting-table">
                <thead>
                    <tr>
                        <th>Персонаж</th>
                        <th>Пол</th>
                        <th>Кол-во реплик</th>
                        <th>Назначенный голос</th>
                    </tr>
                </thead>
                <tbody>
                    {% for c in characters %}
                    <tr>
                        <td class="who">{{ 'Рассказчик' if c.name == 'narrator' else c.name }}{% if c.role and c.role != 'human' and c.role in voice_roles %}<span class="badge-role" title="Определённый типаж персонажа">{{ voice_roles[c.role].short }}</span>{% endif %}{% if c.traits %}<div class="hint" style="font-weight:400;font-size:11px;margin-top:2px;">{{ c.traits|join(', ') }}</div>{% endif %}{% if c.cast_reason %}<div class="hint" style="font-weight:400;font-size:10.5px;color:var(--cyan);margin-top:1px;">{{ c.cast_reason }}</div>{% endif %}</td>
                        <td><span class="badge-gender {{ c.gender }}">{{ '👨 Мужской' if c.gender == 'male' else '👩 Женский' }}</span></td>
                        <td class="num">{{ c.count }}</td>
                        <td>
                            <div class="cast-voice">
                            {% set _cv = voices.get(c.voice, {}) %}
                            <select class="casting-select char-cast-select"
                                    data-row-id="cast-{{ loop.index0 }}"
                                    data-char="{{ c.name }}"
                                    data-label="{{ 'Рассказчик' if c.name == 'narrator' else c.name }}"
                                    data-voice="{{ c.voice }}"
                                    data-hydrated="0"
                                    onmousedown="hydrateCastSelect(this)"
                                    onfocus="hydrateCastSelect(this)"
                                    onblur="dehydrateCastSelect(this)"
                                    onchange="onCastVoiceChange(this)">
                                <option value="{{ c.voice }}" selected>{{ '👨' if _cv.get('gender') == 'male' else ('👩' if _cv.get('gender') == 'female' else '⚪') }} {{ _cv.get('name', c.voice) }}, {{ _cv.get('pitch', '') }}</option>
                            </select>
                            <button type="button" class="btn-play cast-play" onclick="playCastSample(this)"
                                    title="Послушать эталонный образец голоса" aria-label="Послушать образец голоса">▶</button>
                            {% set pl = char_preview_lines.get(c.name, []) %}
                            {% if pl %}
                            <button type="button" class="btn-play cast-line-play" data-char="{{ c.name }}" onclick="playCharLine(this)"
                                    title="Озвучить реальную реплику этого персонажа выбранным голосом">▶ Реплика</button>
                            {% if pl|length > 1 %}
                            <button type="button" class="btn-action-small cast-line-next" data-char="{{ c.name }}" onclick="nextCharLine(this)"
                                    title="Попробовать другую реплику этого персонажа">↻</button>
                            {% endif %}
                            {% endif %}
                            </div>
                            <div class="cast-dup-wrap"></div>
                            <div class="cast-player"></div>
                        </td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>
            </div>

            <!-- Словарь ударений книги -->
            <details class="fold" {{ 'open' if stress_disputed }}>
                <summary>🔤 Ударения в именах и словах{{ ' (спорных: ' ~ stress_disputed ~ ')' if stress_disputed }}</summary>
                <p class="hint">
                    Формат: <code>слово = сл+ово</code> (знак + перед ударной гласной). Строки с # не применяются:
                    уберите #, чтобы закрепить ударение, или исправьте его. Ударение применяется ко всем падежам слова.
                </p>
                <textarea id="stressText" class="code" spellcheck="false" style="min-height: 220px;">{{ stress_text }}</textarea>
                <div class="row mt8">
                    <button class="btn-action-small" onclick="saveStress()">💾 Сохранить ударения</button>
                    <span id="stressSaved" style="font-size: 12px; color: var(--green);"></span>
                </div>
            </details>

            <!-- Построчный редактор реплик -->
            <details class="fold">
                <summary>📝 Построчный редактор реплик сценария (нажмите, чтобы развернуть)</summary>
                <p class="hint">Вы можете изменить текст реплики (например, добавить знак ударения «+»), сменить голос конкретной фразы или удалить строку.</p>
                <div class="script-table-container">
                    <table class="script-table">
                        <thead>
                            <tr>
                                <th style="width: 40px;">#</th>
                                <th style="width: 130px;">Говорящий</th>
                                <th style="width: 140px;">Голос</th>
                                {% if moods %}<th style="width: 110px;">Настроение</th>{% endif %}
                                <th>Текст реплики (редактируемый)</th>
                                <th style="width: 40px;"></th>
                            </tr>
                        </thead>
                        <tbody id="scriptTableBody">
                            {% for item in script[:150] %}
                            <tr data-speaker="{{ item.speaker or 'Рассказчик' }}">
                                <td class="idx">{{ loop.index }}</td>
                                <td class="{{ 'spk-narr' if item.type == 'narrator' else 'spk-char' }}">{{ item.speaker or 'Рассказчик' }}</td>
                                <td>
                                    <select class="casting-select small line-voice-select"
                                            data-voice="{{ item.voice }}"
                                            data-hydrated="0"
                                            onmousedown="hydrateLineVoiceSelect(this)"
                                            onfocus="hydrateLineVoiceSelect(this)"
                                            onblur="dehydrateLineVoiceSelect(this)"
                                            onchange="this.dataset.voice=this.value; updateLineVoice(this, this.value)">
                                        <option value="{{ item.voice }}" selected>{{ voices.get(item.voice, {}).get('name', item.voice) }}</option>
                                    </select>
                                </td>
                                {% if moods %}<td>{% if item.type != 'chapter_title' %}
                                    <select class="casting-select small" onchange="updateLineMood(this, this.value)" title="Настроение сцены: каким образцом голоса читать">
                                        <option value="" {{ 'selected' if not item.mood }}>обычно</option>
                                        {% for m in mood_names %}<option value="{{ m }}" {{ 'selected' if item.mood == m }}>{{ m }}</option>{% endfor %}
                                    </select>{% endif %}
                                </td>{% endif %}
                                <td><input type="text" class="script-text-input" value="{{ item.text }}" onchange="updateLineText(this, this.value)"></td>
                                <td><button class="btn-x" onclick="deleteLine(this)" title="Удалить реплику">✕</button></td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
                {% if script|length > 150 %}
                <div class="hint mt8" style="text-align: center;">(Отображены первые 150 реплик для экономии ресурсов)</div>
                {% endif %}
            </details>

            <div class="mt16">
                <a href="/download_script" class="btn-action-small">📥 Скачать script.json</a>
            </div>
        </div>
        {% endif %}

        <!-- 3. Музыкальные отбивки между главами -->
        <div class="card">
            <h2><span>3. Музыкальные отбивки между главами <i>/ Jingles</i></span></h2>
            <details class="fold jingle-menu" id="jingleMenu">
                <summary>Отбивка: <b id="jingleCurrent">{{ jingles[jingle_style].name if jingle_style in jingles else 'Без музыки' }}</b> (нажмите, чтобы выбрать)</summary>
            <p class="hint" style="margin: 10px 0 12px;">Короткие инструментальные интерлюдии с мягким затуханием (fade out) на границах глав:</p>
            <div id="jingleList">
            {% for j_id, j_info in jingles.items() %}
            <div class="jingle-item" data-jingle-id="{{ j_id }}">
                <label>
                    <input type="radio" name="jingleRadio" value="{{ j_id }}" {{ 'checked' if jingle_style == j_id }} onchange="setJingle('{{ j_id }}')">
                    <div>
                        <div class="j-name">{{ j_info.name }}{% if j_info.custom %}<span class="badge-custom-jingle">свой</span>{% endif %}</div>
                        <div class="hint">{{ j_info.desc }}</div>
                    </div>
                </label>
                <div class="jingle-actions">
                {% if j_id != 'none' %}
                <button type="button" class="btn-play" onclick="playJingle('{{ j_id }}')">▶ Послушать / Play</button>
                {% endif %}
                {% if j_info.custom %}
                <button type="button" class="btn-action-small" onclick="renameJingle('{{ j_id }}')" title="Переименовать джингл">✎</button>
                <button type="button" class="btn-danger-small" onclick="deleteJingle('{{ j_id }}')" title="Удалить джингл">✕</button>
                {% endif %}
                </div>
            </div>
            <div id="jingle-player-{{ j_id }}" style="padding: 0 8px;"></div>
            {% endfor %}
            </div>
            <div class="jingle-add-box">
                <div class="hint" style="margin-bottom: 6px;"><b style="color: var(--green);">+ Добавить свой джингл</b> (MP3, WAV, OGG, M4A, FLAC; до 30 с):</div>
                <div class="row">
                    <input type="text" id="newJingleName" class="field" placeholder="Название джингла" maxlength="60" style="flex: 1; min-width: 170px;">
                    <input type="text" id="newJingleDesc" class="field" placeholder="Описание (необязательно)" maxlength="120" style="flex: 1; min-width: 170px;">
                </div>
                <div class="row mt8">
                    <input type="file" id="newJingleFile" class="field" accept=".mp3,.wav,.ogg,.m4a,.flac,.opus,.aac" style="flex: 1; min-width: 200px;">
                    <button type="button" class="btn-action-small" id="btnUploadJingle" onclick="uploadJingle()">+ Загрузить джингл</button>
                    <span id="jingleUploadMsg" class="hint"></span>
                </div>
            </div>
            </details>
        </div>

        <!-- 4. Каталог голосов -->
        <div class="card">
            <h2><span>4. Каталог голосов ({{ voices|length }}) <i>/ Voices</i></span><a href="/voice_studio" class="btn-studio-cta compact">🎙 Студия голосов · Добавить из аудиокниги →</a></h2>
            <div class="narrator-banner row spread">
                <div>
                    📖 Основной голос рассказчика (авторский текст):
                    <strong id="narratorBannerName">{{ voices[narrator].name }} ({{ '👨 Мужской' if voices[narrator].gender == 'male' else '👩 Женский' }})</strong>
                </div>
                <span class="badge-engine {{ voices[narrator].engine }}" id="narratorBannerBadge">{{ voice_groups[voices[narrator].group].name }}</span>
            </div>
            <p class="hint" style="margin-bottom: 10px;">
                Галочка: голос участвует в автоматической раздаче персонажам. Главным героям достаются самые непохожие голоса.
                Все голоса работают без интернета.
            </p>
            <div class="row" style="gap: 8px; flex-wrap: wrap; margin-bottom: 12px;">
                <button type="button" class="btn-action-small {{ 'preset-live-active' if live_qwen_only }}" id="btnPresetLiveQwen"
                        onclick="applyVoicePreset('live_qwen', true)"
                        title="Включить / выключить блокировку голосов Silero и СНГ (оставить только живые голоса Qwen)">&#9733; Только живые (Qwen){{ ': ВКЛ' if live_qwen_only }}</button>
                <button type="button" class="btn-action-small" id="btnPresetAllVoices"
                        onclick="applyVoicePreset('all_voices')"
                        title="Включить обратно все категории голосов">&#8634; Включить все категории</button>
            </div>
            <div class="gender-filter-bar" id="genderFilterBar">
                <span style="font-size: 12px; font-family: var(--mono); color: var(--muted);">Глобальный фильтр по полу:</span>
                <button type="button" class="gender-check-btn" id="btnGenderMale" data-gender-filter="male"
                        onclick="toggleGenderFilter('male')"
                        title="Включить / отключить показ мужских голосов во всех каталогах и списках выбора">
                    <span class="g-box">✓</span><span>👨 Мужские (<span data-gcnt="male">0</span>)</span><span class="g-off-tag">ВЫКЛ</span>
                </button>
                <button type="button" class="gender-check-btn" id="btnGenderFemale" data-gender-filter="female"
                        onclick="toggleGenderFilter('female')"
                        title="Включить / отключить показ женских голосов во всех каталогах и списках выбора">
                    <span class="g-box">✓</span><span>👩 Женские (<span data-gcnt="female">0</span>)</span><span class="g-off-tag">ВЫКЛ</span>
                </button>
                <button type="button" class="gender-check-btn" id="btnGenderNeutral" data-gender-filter="neutral"
                        onclick="toggleGenderFilter('neutral')"
                        title="Включить / отключить показ средних / нейтральных голосов во всех каталогах и списках выбора">
                    <span class="g-box">✓</span><span>⚪ Средние (<span data-gcnt="neutral">0</span>)</span><span class="g-off-tag">ВЫКЛ</span>
                </button>
            </div>

            {% for sgid, sginfo in voice_subgroups.items() if subgroup_voices[sgid] %}
            <details class="engine-group {{ 'cat-disabled' if sgid in disabled_subgroups }} {{ 'cat-locked' if live_qwen_only and sgid in ('silero', 'silero_cis') }}" data-subgroup="{{ sgid }}" {{ 'open' if sgid == 'narrators' }}>
                <summary class="engine-group-header {{ sgid }}">
                    <div class="engine-group-title">
                        <button type="button"
                                class="voice-toggle sg-cat-toggle {{ 'on' if sgid not in disabled_subgroups }}"
                                id="cat-toggle-{{ sgid }}"
                                onclick="event.preventDefault(); event.stopPropagation(); toggleCategory('{{ sgid }}')"
                                title="Включить / отключить всю категорию (автокастинг и выпадающие списки)"></button>
                        <span>{{ sginfo.name }}</span>
                        {% set n = subgroup_voices[sgid]|length %}
                        <span class="voice-id-tag">{{ n }} {{ 'голос' if n % 10 == 1 and n % 100 != 11 else ('голоса' if n % 10 in [2, 3, 4] and n % 100 not in [12, 13, 14] else 'голосов') }}</span>
                        <span class="badge-used-in-book" id="sg-used-{{ sgid }}" style="display:none;"></span>
                        <span class="badge-cat-off" id="sg-off-{{ sgid }}" {% if sgid not in disabled_subgroups %}style="display:none;"{% endif %}>{{ '🔒 БЛОК (Qwen)' if (live_qwen_only and sgid in ('silero', 'silero_cis')) else 'ВЫКЛ' }}</span>
                    </div>
                    <div class="engine-group-desc">{{ sginfo.desc }}</div>
                </summary>

                {% for vid, info in subgroup_voices[sgid] %}
                <div class="voice-item {{ 'disabled' if vid in excluded }}" id="voice-{{ vid }}" data-gender="{{ info.gender }}">
                    {% if info.auto_cast %}
                    <button class="voice-toggle {{ 'on' if vid not in excluded }}"
                            onclick="toggleVoice('{{ vid }}')"
                            title="Включить / отключить голос для автоматической раздачи персонажам"
                            id="toggle-{{ vid }}"></button>
                    {% else %}
                    <span class="voice-toggle manual" title="Только вручную: в автоматическую раздачу не входит"></span>
                    {% endif %}
                    <div class="voice-info">
                        <div class="voice-header-row">
                            <span class="voice-name">{{ info.name }}</span>
                            <span class="badge-gender {{ info.gender }}">{{ '👨 Мужской' if info.gender == 'male' else ('👩 Женский' if info.gender == 'female' else '⚪ Нейтральный') }}</span>
                            <span class="badge-engine {{ info.engine }}">{{ voice_groups[info.group].name }}</span>
                            <span class="voice-id-tag">{{ vid }} · {{ info.f0 }} Гц</span>
                            {% if voice_takes_counts.get(vid, 1) > 1 %}<span class="badge-takes" title="Эмоциональных дублей (takes)">🎭 {{ voice_takes_counts.get(vid) }} эмоций</span>{% endif %}
                            <span class="badge-used-in-book" id="used-badge-{{ vid }}" style="display:none;"></span>
                        </div>
                        <div class="voice-desc" id="voice-desc-{{ vid }}">{{ info.desc }}</div>
                        <div class="voice-roles-row" id="voice-tags-view-{{ vid }}" style="margin-top:4px;gap:4px;flex-wrap:wrap;align-items:center;">
                            {% set cur_tags = voice_tags_map.get(vid, []) %}
                            {% set ns_ap = namespace(done=False) %}{% for tg in cur_tags %}{% if not ns_ap.done and tg in voice_arch_tags %}{% set ns_ap.done = True %}<span class="badge-tag primary-arch" title="Основной архетип: {{ voice_tag_hints.get(tg, '') }}">★ {{ tg }}</span>{% else %}<span class="badge-tag" title="{{ voice_tag_hints.get(tg, '') }}">{{ tg }}</span>{% endif %}{% endfor %}
                            <button type="button" class="btn-action-small" style="font-size:10.5px;padding:1px 7px;" onclick="toggleVoiceMetaEdit('{{ vid }}')">&#127991; Теги / описание</button>
                        </div>
                        <div class="voice-meta-edit" id="meta-edit-{{ vid }}" style="display:none;margin-top:6px;padding:8px;border:1px solid var(--line-dim);border-radius:4px;background:rgba(0,0,0,0.22);"></div>
                        <div class="voice-roles-row" id="roles-{{ vid }}">
                            <span class="roles-label">Допуск автокастинга:</span>
                            {% set cur_roles = voice_roles_map.get(vid, []) %}
                            {% for rid, rinfo in voice_roles.items() %}
                            <button type="button"
                                    class="role-chip {{ 'on' if rid in cur_roles }}"
                                    data-vid="{{ vid }}"
                                    data-role="{{ rid }}"
                                    onclick="toggleVoiceRole('{{ vid }}', '{{ rid }}')"
                                    title="{{ rinfo.name }}">{{ rinfo.short }}</button>
                            {% endfor %}
                            <span class="roles-manual-tag" id="roles-manual-{{ vid }}" {% if cur_roles %}style="display:none;"{% endif %}>только вручную</span>
                        </div>
                    </div>
                    <div class="voice-actions">
                        <button class="btn-narrator {{ 'active' if vid == narrator }}" onclick="setNarrator('{{ vid }}')" id="narrator-btn-{{ vid }}">
                            {{ '⭐ Рассказчик' if vid == narrator else 'Сделать рассказчиком' }}
                        </button>
                        <button class="btn-play" onclick="playSample('{{ vid }}')" id="play-{{ vid }}">▶ Послушать</button>
                    </div>
                </div>
                <div id="player-{{ vid }}" class="voice-player-wrap" data-gender="{{ info.gender }}" style="padding: 0 8px 6px 8px;"></div>
                {% endfor %}
            </details>
            {% endfor %}

            <!-- Общий словарь ударений -->
            <details class="fold">
                <summary>📚 Общий словарь ударений для всех книг ({{ common_count }} форм)</summary>
                <p class="hint">
                    Формат: <code>слово = сл+ово</code> применяется только к этой форме слова;
                    <code>слово = сл+ово *</code> со звёздочкой ко всем падежам. Строки с # не применяются.
                    Словарь книги важнее общего.
                </p>
                <textarea id="commonStressText" class="code" spellcheck="false" style="min-height: 260px;">{{ common_stress_text }}</textarea>
                <div class="row mt8">
                    <button class="btn-action-small" onclick="saveStress('common')">💾 Сохранить общий словарь</button>
                    <span id="commonStressSaved" style="font-size: 12px; color: var(--green);"></span>
                </div>
            </details>
        </div>

        <!-- 5. Формат и скорость -->
        <div class="card">
            <h2><span>5. Формат и скорость чтения <i>/ Output</i></span></h2>
            <div style="display: flex; flex-direction: column; gap: 8px;">
                <label class="format-radio-label">
                    <input type="radio" name="formatRadio" value="both" {{ 'checked' if export_format == 'both' }} onchange="setFormat('both')">
                    <div>
                        <b>📦 Оба формата (MP3 + M4B), рекомендуется</b>
                        <div class="hint">Создаст универсальный MP3 и аудиокнигу M4B с интерактивными главами и обложкой</div>
                    </div>
                </label>
                <label class="format-radio-label">
                    <input type="radio" name="formatRadio" value="mp3" {{ 'checked' if export_format == 'mp3' }} onchange="setFormat('mp3')">
                    <div>
                        <b>🎵 Только MP3</b>
                        <div class="hint">Классический файл для любых магнитол, плееров и старых телефонов</div>
                    </div>
                </label>
                <label class="format-radio-label">
                    <input type="radio" name="formatRadio" value="m4b" {{ 'checked' if export_format == 'm4b' }} onchange="setFormat('m4b')">
                    <div>
                        <b>📚 Только M4B</b>
                        <div class="hint">Специализированный контейнер аудиокниг (Smart AudioBook Player, Apple Books)</div>
                    </div>
                </label>
            </div>

            <div class="speed-box">
                <div class="speed-head">
                    <b>⏱ Скорость чтения</b>
                    <span class="speed-value" id="speedValue">{{ speed_text }}</span>
                </div>
                <input type="range" id="speedRange" min="{{ speed_min }}" max="{{ speed_max }}" step="{{ speed_step }}" value="{{ speed }}"
                       oninput="showSpeed(this.value)" onchange="setSpeed(this.value)" {{ 'disabled' if is_running }}>
                <div class="speed-ticks">
                    <span style="left: 0;">{{ speed_min }}×</span>
                    <span class="tick-one" style="left: {{ speed_one_pct }}%;">▲ 1× обычная</span>
                    <span style="right: 0;">{{ speed_max }}×</span>
                </div>
                <p class="hint mt8">
                    Скорость одна на все голоса книги: рассказчика, персонажей, орков и гретчинов. Сами голоса заранее выровнены по темпу рассказчика,
                    поэтому при любой скорости никто не говорит заметно быстрее или медленнее остальных. Образцы голосов в каталоге тоже звучат на этой скорости.
                    Голос не становится выше или ниже, меняется только темп, паузы между репликами тоже. Отбивки между главами звучат как есть.
                    Уже озвученные фразы берутся из кэша, поэтому пересобрать книгу на другой скорости можно быстро.
                </p>
                <div class="speed-actions">
                    <button class="btn-play" onclick="playSpeedSample()">▶ Послушать рассказчика на этой скорости</button>
                    <button class="btn-play" onclick="resetSpeed()" {{ 'disabled' if is_running }}>↺ Обычная скорость</button>
                </div>
                <div id="speed-player" style="padding: 0 4px;"></div>
            </div>
        </div>

        <!-- 6. Запуск -->
        <div class="card">
            <h2><span>6. Запуск озвучки <i>/ Run</i></span></h2>
            <div style="display: flex; flex-direction: column; gap: 8px; margin-bottom: 12px;">
                <label class="format-radio-label">
                    <input type="radio" name="synthRadio" value="espeech" {{ 'checked' if synth == 'espeech' }} onchange="setSynth('espeech')" {{ 'disabled' if is_running }}>
                    <div>
                        <b>🎙 ESpeech на видеокарте ноутбука (звучит лучше)</b>
                        <div class="hint">Те же голоса персонажей, клонированные нейросетью. Ударения: Silero и словари книги, выделение слов RUAccent.
                        Озвучка на ноутбуке запускается сама при входе в Windows; если ноутбук не отвечает, нажми «Подключить».
                        Ноутбук: <span id="espeechStatus">проверяю...</span>
                        <span class="laptop-ctl">
                            <button type="button" class="btn-action-small laptop-btn" id="laptopConnect" style="display:none"
                                    onclick="laptopAction(event, 'connect')" title="Запустить на ноутбуке сервер ESpeech, сервер RVC и туннель на Freeman">Подключить</button>
                            <button type="button" class="btn-action-small laptop-btn" id="laptopDisconnect" style="display:none"
                                    onclick="laptopAction(event, 'disconnect')" title="Остановить озвучку на ноутбуке и освободить видеокарту">Отключить</button>
                            <span id="laptopMsg"></span>
                        </span></div>
                    </div>
                </label>
                <label class="format-radio-label">
                    <input type="radio" name="synthRadio" value="silero" {{ 'checked' if synth != 'espeech' }} onchange="setSynth('silero')" {{ 'disabled' if is_running }}>
                    <div>
                        <b>🖥 Silero на процессоре Freeman</b>
                        <div class="hint">Как раньше: работает без ноутбука</div>
                    </div>
                </label>
                <label class="format-radio-label">
                    <input type="checkbox" id="moodsBox" {{ 'checked' if moods }} onchange="setMoods(this.checked)" {{ 'disabled' if is_running }}>
                    <div>
                        <b>🎭 Живое чтение: настроение сцены</b>
                        <div class="hint">Только с ESpeech. Модель разметки ставит каждому абзацу и реплике настроение: спокойно, напряжённо,
                        погоня, бой, тихо (видно и правится в редакторе реплик). Голоса с образцами под настроение читают образцом этого
                        настроения: рассказчик «Кузнецов (живое чтение)», комиссар, офицер гвардии; остальные голоса как обычно.
                        Паузы после абзаца тоже по настроению. Разметка дольше примерно на минуту на главу; рассказчик Кузнецов
                        озвучивает в 3-4 раза дольше, чем звучит книга. Включи до разметки, чтобы настроение было в редакторе.</div>
                    </div>
                </label>
            </div>
            <button class="btn-start" id="btnStart" onclick="startSynthesis()" {{ 'disabled' if is_running or not file_name }}>
                {{ 'Идёт озвучка...' if is_running else 'Начать озвучку' }}
            </button>
            <button class="btn-action-small mt12" id="btnCancel" onclick="cancelJob()" style="{{ '' if is_running else 'display:none;' }}">✖ Отменить озвучку</button>
            <p class="hint mt8">Озвучка идёт в отдельном сервисе: можно закрыть страницу, перезапуск бота или веба её не прервёт.</p>
        </div>

        <!-- 7. Прогресс и результат -->
        <div class="card" id="progressCard" style="{{ '' if is_running or progress_lines else 'display:none' }}">
            <h2>
                <span>Прогресс <i>/ Progress</i></span>
                <span class="status-badge {{ 'status-running' if is_running else 'status-idle' }}" id="statusBadge">{{ 'В работе' if is_running else current_stage }}</span>
            </h2>
            <div class="progress-bar-outer"><div class="progress-bar-inner" id="progressBar"></div></div>
            <div class="log-box" id="logBox">
                {% for line in progress_lines %}
                <div class="log-line {{ 'highlight' if 'ГОТОВО' in line or 'M4B ГОТОВ' in line or 'MP3 ГОТОВ' in line else '' }}">{{ line }}</div>
                {% endfor %}
            </div>
            <div id="downloadArea" class="mt16" style="{{ '' if result_mp3 or result_m4b else 'display:none' }}">
                <h3 class="done-title">Готово к скачиванию:</h3>
                <div id="downloadButtons">
                    {% if result_mp3 %}<a href="/download/mp3" class="btn-download">🎵 Скачать MP3</a>{% endif %}
                    {% if result_m4b %}<a href="/download/m4b" class="btn-download m4b">📚 Скачать M4B (с главами)</a>{% endif %}
                </div>
            </div>
        </div>
    </div>
    <div class="foot">{{ project_title|upper }} // FREEMAN // QWEN + SILERO // OFFLINE STUDIO</div>

    <script>
        // Фон в духе терминала: редкие столбцы нулей и единиц, медленно и только когда вкладка видна
        (function () {
            const cv = document.getElementById('matrix');
            if (!cv || !cv.getContext) return;
            const ctx = cv.getContext('2d');
            const still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
            const size = 15;
            let cols = [], w = 0, h = 0;
            function resize() {
                const dpr = Math.min(window.devicePixelRatio || 1, 2);
                w = window.innerWidth; h = window.innerHeight;
                cv.width = w * dpr; cv.height = h * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
                const n = Math.ceil(w / size);
                cols = Array.from({ length: n }, () => ({ y: Math.random() * h, v: 0.4 + Math.random() * 0.9, on: Math.random() < 0.8 }));
                ctx.fillStyle = '#020805'; ctx.fillRect(0, 0, w, h);
            }
            function frame() {
                ctx.fillStyle = 'rgba(2, 8, 5, 0.07)';
                ctx.fillRect(0, 0, w, h);
                ctx.font = '13px ' + getComputedStyle(document.documentElement).getPropertyValue('--mono');
                cols.forEach((c, i) => {
                    if (!c.on) return;
                    const bright = Math.random() < 0.06;
                    ctx.fillStyle = bright ? 'rgba(150, 255, 180, 0.85)' : 'rgba(60, 190, 100, 0.55)';
                    ctx.fillText(Math.random() < 0.5 ? '0' : '1', i * size, c.y);
                    c.y += size * c.v;
                    if (c.y > h + size) { c.y = -size * Math.random() * 20; c.on = Math.random() < 0.8; }
                });
            }
            resize();
            window.addEventListener('resize', resize);
            if (still) { for (let k = 0; k < 60; k++) frame(); return; }
            setInterval(() => { if (!document.hidden && document.hasFocus()) frame(); }, 150);
        })();

        // Состояние сервера в шапке
        function refreshSys() {
            fetch('/sysinfo').then(r => r.json()).then(d => {
                document.getElementById('sysMem').textContent = d.mem;
                document.getElementById('sysCpu').textContent = d.cpu;
                document.getElementById('sysIp').textContent = d.ip;
                const llm = document.getElementById('sysLlm');
                llm.textContent = d.llm ? 'ONLINE' : 'OFFLINE';
                llm.className = d.llm ? 'ok' : 'bad';
            }).catch(() => {});
        }
        refreshSys();
        setInterval(() => { if (!document.hidden) refreshSys(); }, 5000);
    </script>

    <script>
        let pollTimer = null;
        const HAS_BOOK = {{ 'true' if file_name else 'false' }};

        const BOOK_EXTS = ['fb2', 'epub', 'txt', 'rtf', 'doc', 'docx', 'html', 'htm', 'zip'];

        function uploadFile(input) {
            if (!input.files || !input.files[0]) return;
            const file = input.files[0];
            const ext = (file.name.split('.').pop() || '').toLowerCase();
            if (!BOOK_EXTS.includes(ext)) {
                alert('Этот файл не книга: ' + file.name + '. Подходят ' + BOOK_EXTS.join(', ').toUpperCase());
                return;
            }
            const formData = new FormData();
            formData.append('file', file);

            const btn = document.getElementById('btnStart');
            if (btn) { btn.disabled = true; btn.textContent = 'Анализ книги...'; }

            fetch('/upload', { method: 'POST', body: formData })
                .then(r => r.json())
                .then(data => {
                    if (data.ok) waitAnalysis();
                    else { alert('Ошибка: ' + data.error); if (btn) { btn.disabled = !HAS_BOOK; btn.textContent = 'Начать озвучку'; } }
                })
                .catch(err => {
                    alert('Не удалось загрузить файл: ' + err);
                    if (btn) { btn.disabled = !HAS_BOOK; btn.textContent = 'Начать озвучку'; }
                });
            if (input.value !== undefined) input.value = '';  // тот же файл можно выбрать ещё раз
        }

        // Перетаскивание файла в область загрузки. Файл, брошенный мимо области,
        // браузер не открывает вместо страницы.
        (function () {
            const area = document.getElementById('uploadArea');
            const hasFiles = e => e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
            let depth = 0;
            window.addEventListener('dragover', e => { if (hasFiles(e)) e.preventDefault(); });
            window.addEventListener('drop', e => { if (hasFiles(e)) e.preventDefault(); });
            if (!area) return;
            area.addEventListener('dragenter', e => {
                if (!hasFiles(e)) return;
                e.preventDefault(); depth++; area.classList.add('drag-over');
            });
            area.addEventListener('dragover', e => {
                if (!hasFiles(e)) return;
                e.preventDefault(); e.dataTransfer.dropEffect = 'copy';
            });
            area.addEventListener('dragleave', () => {
                depth = Math.max(0, depth - 1);
                if (!depth) area.classList.remove('drag-over');
            });
            area.addEventListener('drop', e => {
                e.preventDefault(); depth = 0; area.classList.remove('drag-over');
                const files = e.dataTransfer && e.dataTransfer.files;
                if (!files || !files.length) return;
                if (files.length > 1) { alert('Перетащите один файл книги'); return; }
                uploadFile({ files: files });
            });
        })();

        function resetBook() {
            if (!confirm('Сбросить текущую книгу? Готовые файлы озвучки на сервере останутся, настройки голосов тоже.')) return;
            fetch('/reset', { method: 'POST' }).then(r => r.json()).then(d => {
                if (d.ok) location.reload();
                else alert('Ошибка: ' + d.error);
            });
        }

        function waitAnalysis() {
            const box = document.getElementById('analysisStatus');
            box.style.display = '';
            fetch('/analysis_status').then(r => r.json()).then(d => {
                if (d.running) {
                    box.textContent = '⏳ ' + d.text;
                    setTimeout(waitAnalysis, 2000);
                } else {
                    location.reload();
                }
            }).catch(() => setTimeout(waitAnalysis, 4000));
        }

        function cancelJob() {
            if (!confirm('Отменить озвучку?')) return;
            fetch('/cancel', { method: 'POST' }).then(r => r.json()).then(d => {
                if (!d.ok) alert(d.error || 'Нечего отменять');
            });
        }

        function saveStress(which) {
            const common = which === 'common';
            fetch(common ? '/stress_common' : '/stress', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: document.getElementById(common ? 'commonStressText' : 'stressText').value })
            }).then(r => r.json()).then(d => {
                const el = document.getElementById(common ? 'commonStressSaved' : 'stressSaved');
                if (!d.ok) { el.style.color = 'var(--red)'; el.textContent = d.error; return; }
                el.style.color = d.bad.length ? 'var(--amber)' : 'var(--green)';
                el.textContent = 'Сохранено, применяется слов: ' + d.applied +
                    (d.bad.length ? '. Не понял строки: ' + d.bad.join('; ') : '');
            });
        }

        function setFormat(fmt) {
            fetch('/set_format', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ format: fmt })
            });
        }

        function _jingleTitleOnly(itemEl) {
            if (!itemEl) return '';
            const n = itemEl.querySelector('.j-name');
            if (!n) return '';
            const clone = n.cloneNode(true);
            clone.querySelectorAll('.badge-custom-jingle').forEach(b => b.remove());
            return clone.textContent.trim();
        }

        function setJingle(style) {
            const radio = document.querySelector('input[name="jingleRadio"][value="' + style + '"]');
            const cur = document.getElementById('jingleCurrent');
            if (radio && cur) cur.textContent = _jingleTitleOnly(radio.closest('.jingle-item'));
            fetch('/set_jingle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ jingle: style })
            });
        }

        function uploadJingle() {
            const nameInp = document.getElementById('newJingleName');
            const descInp = document.getElementById('newJingleDesc');
            const fileInp = document.getElementById('newJingleFile');
            const btn = document.getElementById('btnUploadJingle');
            const msg = document.getElementById('jingleUploadMsg');
            const name = (nameInp.value || '').trim();
            if (!name) {
                msg.style.color = 'var(--amber)';
                msg.textContent = 'Укажи название джингла';
                nameInp.focus();
                return;
            }
            if (!fileInp.files || !fileInp.files[0]) {
                msg.style.color = 'var(--amber)';
                msg.textContent = 'Выбери аудиофайл';
                return;
            }
            const fd = new FormData();
            fd.append('name', name);
            fd.append('desc', (descInp.value || '').trim());
            fd.append('file', fileInp.files[0]);
            btn.disabled = true;
            msg.style.color = 'var(--cyan)';
            msg.textContent = 'Загружаю и конвертирую...';
            fetch('/upload_jingle', { method: 'POST', body: fd })
                .then(r => r.json())
                .then(d => {
                    btn.disabled = false;
                    if (!d.ok) {
                        msg.style.color = 'var(--red)';
                        msg.textContent = d.error || 'Не удалось загрузить джингл';
                        return;
                    }
                    const list = document.getElementById('jingleList');
                    if (list) {
                        const item = document.createElement('div');
                        item.className = 'jingle-item';
                        item.dataset.jingleId = d.id;
                        item.innerHTML = '<label>'
                            + '<input type="radio" name="jingleRadio" value="' + escapeHtml(d.id) + '" onchange="setJingle(\\'' + escapeHtml(d.id) + '\\')">'
                            + '<div><div class="j-name">' + escapeHtml(d.jingle.name) + '<span class="badge-custom-jingle">свой</span></div>'
                            + '<div class="hint">' + escapeHtml(d.jingle.desc) + '</div></div>'
                            + '</label>'
                            + '<div class="jingle-actions">'
                            + '<button type="button" class="btn-play" onclick="playJingle(\\'' + escapeHtml(d.id) + '\\')">▶ Послушать / Play</button>'
                            + '<button type="button" class="btn-action-small" onclick="renameJingle(\\'' + escapeHtml(d.id) + '\\')" title="Переименовать джингл">✎</button>'
                            + '<button type="button" class="btn-danger-small" onclick="deleteJingle(\\'' + escapeHtml(d.id) + '\\')" title="Удалить джингл">✕</button>'
                            + '</div>';
                        const player = document.createElement('div');
                        player.id = 'jingle-player-' + d.id;
                        player.style.padding = '0 8px';
                        list.appendChild(item);
                        list.appendChild(player);
                    }
                    nameInp.value = '';
                    descInp.value = '';
                    fileInp.value = '';
                    msg.style.color = 'var(--green)';
                    msg.textContent = 'Джингл «' + d.jingle.name + '» добавлен!';
                })
                .catch(err => {
                    btn.disabled = false;
                    msg.style.color = 'var(--red)';
                    msg.textContent = 'Ошибка сети: ' + String(err);
                });
        }

        function renameJingle(jId) {
            const item = document.querySelector('.jingle-item[data-jingle-id="' + jId + '"]');
            const oldName = _jingleTitleOnly(item);
            const newName = prompt('Новое название джингла:', oldName);
            if (newName === null) return;
            const trimmed = newName.trim();
            if (!trimmed) { alert('Название не может быть пустым'); return; }
            fetch('/rename_jingle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id: jId, name: trimmed })
            }).then(r => r.json()).then(d => {
                if (!d.ok) { alert(d.error || 'Не удалось переименовать'); return; }
                if (item) {
                    const n = item.querySelector('.j-name');
                    if (n) n.innerHTML = escapeHtml(d.jingle.name) + '<span class="badge-custom-jingle">свой</span>';
                    const radio = item.querySelector('input[name="jingleRadio"]');
                    const cur = document.getElementById('jingleCurrent');
                    if (radio && radio.checked && cur) cur.textContent = d.jingle.name;
                }
            }).catch(err => alert('Ошибка: ' + String(err)));
        }

        function deleteJingle(jId) {
            const item = document.querySelector('.jingle-item[data-jingle-id="' + jId + '"]');
            const name = _jingleTitleOnly(item) || jId;
            if (!confirm('Удалить пользовательский джингл «' + name + '»?')) return;
            fetch('/delete_jingle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id: jId })
            }).then(r => r.json()).then(d => {
                if (!d.ok) { alert(d.error || 'Не удалось удалить джингл'); return; }
                if (item) item.remove();
                const pl = document.getElementById('jingle-player-' + jId);
                if (pl) pl.remove();
                if (d.reset_to_none) {
                    const noneRadio = document.querySelector('input[name="jingleRadio"][value="none"]');
                    if (noneRadio) noneRadio.checked = true;
                    const cur = document.getElementById('jingleCurrent');
                    if (cur) cur.textContent = 'Без музыки';
                }
            }).catch(err => alert('Ошибка: ' + String(err)));
        }

        function speedText(v) {
            v = Math.round(parseFloat(v) * 100) / 100;
            if (Math.abs(v - 1) < 0.001) return 'обычная (1×)';
            const pct = Math.round(Math.abs(v - 1) * 100);
            return v + '× (' + (v > 1 ? 'быстрее' : 'медленнее') + ' на ' + pct + '%)';
        }

        function readerSpeed() {
            const r = document.getElementById('speedRange');
            return r ? parseFloat(r.value) || 1 : 1;
        }

        function withReaderSpeed(a) {
            // Браузер меняет темп так же, как сборка: без смены высоты голоса (preservesPitch)
            if (!a) return;
            a.preservesPitch = true;
            a.playbackRate = readerSpeed();
            a.addEventListener('play', () => { a.playbackRate = readerSpeed(); });
        }

        function showSpeed(v) {
            document.getElementById('speedValue').textContent = speedText(v);
            // одна скорость на все голоса: и пробный рассказчик, и открытые образцы голосов каталога
            document.querySelectorAll('#speed-player audio, [id^="player-"] audio').forEach(a => { a.playbackRate = parseFloat(v); });
        }

        function setSpeed(v) {
            showSpeed(v);
            fetch('/set_speed', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ speed: parseFloat(v) })
            }).then(r => r.json()).then(d => {
                if (!d.ok) { alert(d.error); return; }
                document.getElementById('speedRange').value = d.speed;
                showSpeed(d.speed);
            });
        }

        function resetSpeed() {
            document.getElementById('speedRange').value = 1;
            setSpeed(1);
        }

        function playSpeedSample() {
            const box = document.getElementById('speed-player');
            box.innerHTML = '';
            mountCyberAudio(box, '/sample/{{ narrator }}', { autoplay: true, fullWidth: true });
        }

        function _renderSeriesList(list) {
            const arr = Array.isArray(list) ? list : [];
            const cnt = document.getElementById('seriesCount');
            if (cnt) cnt.textContent = String(arr.length);
            const dl = document.getElementById('seriesList');
            if (dl) {
                dl.innerHTML = '';
                arr.forEach(s => {
                    const opt = document.createElement('option');
                    opt.value = s.name;
                    opt.textContent = s.characters + ' персонажей, книг: ' + s.books;
                    dl.appendChild(opt);
                });
            }
            const box = document.getElementById('seriesManageList');
            if (!box) return;
            if (!arr.length) {
                box.innerHTML = '<div class="hint mt8">Сохранённых серий пока нет.</div>';
                return;
            }
            box.innerHTML = arr.map(s => {
                const stressTxt = s.has_stress ? ', словарь ударений' : '';
                return '<div class="series-row" data-slug="' + escapeHtml(s.slug) + '" data-name="' + escapeHtml(s.name) + '">'
                    + '<div><b style="color: #fff;">' + escapeHtml(s.name) + '</b> '
                    + '<span class="series-meta">(' + s.characters + ' перс., книг: ' + s.books + stressTxt + ')</span></div>'
                    + '<div class="row" style="gap: 6px;">'
                    + '<button type="button" class="btn-action-small" onclick="pickSeries(this)">Выбрать</button>'
                    + '<button type="button" class="btn-danger-small" onclick="deleteSeriesItem(this)">✕ Удалить</button>'
                    + '</div></div>';
            }).join('');
        }

        let _seriesFlashTimer = null;

        function _flashSeriesBtn(label) {
            const btn = document.getElementById('btnSaveSeries');
            if (!btn) return;
            if (_seriesFlashTimer) clearTimeout(_seriesFlashTimer);
            btn.classList.remove('btn-save-flash');
            void btn.offsetWidth;
            btn.classList.add('btn-save-flash');
            btn.textContent = label;
            _seriesFlashTimer = setTimeout(() => {
                btn.classList.remove('btn-save-flash');
                btn.textContent = 'Запомнить';
                _seriesFlashTimer = null;
            }, 1800);
        }

        function setSeries(saveCurrent) {
            const btn = document.getElementById('btnSaveSeries');
            const isSaveBtn = (saveCurrent !== false);
            if (isSaveBtn && btn) {
                btn.disabled = true;
                btn.textContent = 'Сохраняю...';
            }
            fetch('/set_series', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    series: document.getElementById('seriesInput').value,
                    save_current: isSaveBtn
                })
            }).then(r => r.json()).then(d => {
                if (btn) btn.disabled = false;
                const el = document.getElementById('seriesSaved');
                el.style.color = d.ok ? 'var(--green)' : 'var(--red)';
                el.classList.remove('saved-pulse');
                void el.offsetWidth;
                el.classList.add('saved-pulse');
                if (!d.ok) {
                    if (isSaveBtn && btn) btn.textContent = 'Запомнить';
                    el.textContent = d.error || 'Ошибка сохранения серии';
                    return;
                }
                if (Array.isArray(d.series_all)) _renderSeriesList(d.series_all);
                const atTxt = d.saved_at ? (' в ' + d.saved_at) : '';
                if (!d.series) {
                    if (isSaveBtn && btn) btn.textContent = 'Запомнить';
                    el.textContent = 'Серия определится по книге';
                } else if (d.saved_chars > 0 && d.updated) {
                    _flashSeriesBtn('↻ Обновлено!');
                    el.textContent = '↻ Повторно сохранено: подборка голосов на роли по книге обновлена в серии «' + d.series + '» (' + d.saved_chars + ' перс.)' + atTxt;
                } else if (d.saved_chars > 0) {
                    _flashSeriesBtn('✓ Сохранено!');
                    el.textContent = '✓ Серия «' + d.series + '» создана: подборка голосов на роли сохранена (' + d.saved_chars + ' перс.)' + atTxt;
                } else if (!isSaveBtn) {
                    el.textContent = 'Выбрана серия: ' + d.series;
                } else {
                    _flashSeriesBtn('✓ Запомнено!');
                    el.textContent = 'Серия «' + d.series + '» запомнена (подборка голосов сохранится после разметки книги)';
                }
            }).catch(err => {
                if (btn) { btn.disabled = false; btn.textContent = 'Запомнить'; }
                const el = document.getElementById('seriesSaved');
                if (el) { el.style.color = 'var(--red)'; el.textContent = 'Ошибка сети: ' + String(err); }
            });
        }

        function pickSeries(btn) {
            const row = btn.closest('.series-row');
            if (!row) return;
            document.getElementById('seriesInput').value = row.dataset.name || '';
            setSeries(false);
        }

        function _performDeleteSeries(name, slug, triggerBtn) {
            if (!confirm('Удалить конфиг серии «' + name + '»?\\nБудут удалены сохранённые голоса персонажей и словарь ударений серии. Готовые аудиокниги и сценарии останутся.')) return;
            if (triggerBtn) triggerBtn.disabled = true;
            fetch('/delete_series', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ series: name, slug: slug || '', delete_stress: true })
            }).then(r => r.json()).then(d => {
                if (!d.ok) {
                    if (triggerBtn) triggerBtn.disabled = false;
                    const elErr = document.getElementById('seriesSaved');
                    if (elErr) {
                        elErr.style.color = 'var(--red)';
                        elErr.textContent = d.error || 'Не удалось удалить серию';
                    } else {
                        alert(d.error || 'Не удалось удалить серию');
                    }
                    return;
                }
                if (triggerBtn) triggerBtn.disabled = false;
                const row = document.querySelector('.series-row[data-slug="' + CSS.escape(d.slug) + '"]');
                if (row) row.remove();
                const list = Array.isArray(d.series_all) ? d.series_all : [];
                const cnt = document.getElementById('seriesCount');
                if (cnt) cnt.textContent = String(list.length);
                const dl = document.getElementById('seriesList');
                if (dl) {
                    dl.innerHTML = '';
                    list.forEach(s => {
                        const opt = document.createElement('option');
                        opt.value = s.name;
                        opt.textContent = s.characters + ' персонажей, книг: ' + s.books;
                        dl.appendChild(opt);
                    });
                }
                const box = document.getElementById('seriesManageList');
                if (box && list.length === 0) {
                    box.innerHTML = '<div class="hint mt8">Сохранённых серий пока нет.</div>';
                }
                const inp = document.getElementById('seriesInput');
                if (inp && (d.cleared_current || (inp.value || '').trim().toLowerCase() === (name || '').trim().toLowerCase())) {
                    inp.value = '';
                }
                if (d.cleared_current) {
                    const info = document.getElementById('bookSeriesInfo');
                    if (info) info.style.display = 'none';
                }
                const el = document.getElementById('seriesSaved');
                if (el) {
                    el.style.color = 'var(--green)';
                    el.textContent = 'Серия «' + name + '» удалена';
                }
            }).catch(err => {
                if (triggerBtn) triggerBtn.disabled = false;
                alert('Не удалось удалить серию: ' + (err && err.message ? err.message : err));
            });
        }

        function deleteSeriesItem(btn) {
            const row = btn.closest('.series-row');
            if (!row) return;
            _performDeleteSeries(row.dataset.name || '', row.dataset.slug || '', btn);
        }

        function deleteSelectedSeries() {
            const inp = document.getElementById('seriesInput');
            const name = inp ? (inp.value || '').trim() : '';
            if (!name) {
                const el = document.getElementById('seriesSaved');
                if (el) {
                    el.style.color = 'var(--amber)';
                    el.textContent = 'Выбери серию из списка, чтобы удалить';
                }
                if (inp) inp.focus();
                return;
            }
            _performDeleteSeries(name, '', document.getElementById('btnDeleteSeries'));
        }

        function setUniverse() {
            fetch('/set_universe', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ universe: document.getElementById('universeSelect').value })
            }).then(r => r.json()).then(d => {
                const el = document.getElementById('universeSaved');
                el.style.color = d.ok ? 'var(--green)' : 'var(--red)';
                if (d.ok && d.applied && d.applied.length) {
                    el.textContent = 'Запомнено: ' + d.label + ' | Канон: ' + d.applied.join(', ');
                    setTimeout(() => location.reload(), 700);
                } else {
                    el.textContent = d.ok ? 'Запомнено: ' + d.label : d.error;
                }
            });
        }

        function setSynth(s) {
            fetch('/set_synth', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ synth: s })
            });
        }

        function setMoods(on) {
            fetch('/set_moods', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ moods: on })
            });
        }

        function updateLineMood(el, mood) {
            postLine('/update_script_line', { index: lineIndex(el), mood: mood });
        }

        function showEspeechStatus(ok) {
            const el = document.getElementById('espeechStatus');
            if (!el) return;
            el.textContent = ok ? 'на связи' : 'не отвечает';
            el.style.color = ok ? 'var(--green)' : 'var(--red)';
            document.getElementById('laptopConnect').style.display = ok ? 'none' : '';
            document.getElementById('laptopDisconnect').style.display = ok ? '' : 'none';
        }

        function checkEspeech() {
            return fetch('/espeech_status').then(r => r.json()).then(d => { showEspeechStatus(d.ok); return d.ok; })
                .catch(() => false);
        }
        checkEspeech();

        // «Подключить»: Freeman запускает на ноутбуке задачу планировщика, страница ждёт ответа сервера до 3 минут.
        // «Отключить»: гасит озвучку на ноутбуке (не во время озвучки на нём)
        function laptopAction(ev, action) {
            ev.preventDefault();  // кнопки внутри подписи переключателя: не переключать его
            ev.stopPropagation();
            if (action === 'disconnect' && !confirm('Остановить озвучку на ноутбуке? Видеокарта освободится, ESpeech не будет работать до «Подключить».')) return;
            const msg = document.getElementById('laptopMsg');
            const btns = document.querySelectorAll('.laptop-btn');
            const done = (text, bad) => {
                msg.textContent = text;
                msg.style.color = bad ? 'var(--red)' : 'var(--green)';
                btns.forEach(b => b.disabled = false);
            };
            btns.forEach(b => b.disabled = true);
            msg.style.color = '';
            msg.textContent = action === 'connect' ? 'подключаю...' : 'отключаю...';
            fetch('/laptop/' + action, { method: 'POST' }).then(r => r.json()).then(d => {
                if (!d.ok) return done(d.error, true);
                if (action === 'disconnect' || d.online) return checkEspeech().then(() => done(d.message));
                const t0 = Date.now();
                const tick = () => checkEspeech().then(ok => {
                    const sec = Math.round((Date.now() - t0) / 1000);
                    if (ok) return done(`ноутбук подключён за ${sec} с`);
                    if (sec > 180) return done('за 3 минуты не ответил: проверь, что ноутбук включён и в Windows выполнен вход', true);
                    msg.textContent = `${d.message}... ${sec} с`;
                    setTimeout(tick, 5000);
                });
                msg.textContent = d.message;
                setTimeout(tick, 5000);
            }).catch(() => done('нет ответа от веба', true));
        }

        function setAnalysisMode(mode) {
            fetch('/set_analysis_mode', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ mode: mode })
            });
        }

        function reanalyzeBook() {
            const btn = document.getElementById('btnReanalyze');
            btn.disabled = true;
            btn.textContent = 'Анализ...';
            fetch('/reanalyze', { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (data.ok) waitAnalysis();
                    else { alert('Ошибка: ' + data.error); btn.disabled = false; btn.textContent = '🔄 Переразметить'; }
                });
        }

        const VOICE_CATALOG_GROUPS = {{ voice_catalog_js|tojson }};
        const CURRENT_NARRATOR = {{ narrator|tojson }};
        const SERVER_DISABLED_SUBGROUPS = {{ disabled_subgroups|tojson }};
        const LS_SUBGROUPS_KEY = 'lenin_voice_subgroups_v1';
        const LS_HIDE_USED_KEY = 'lenin_hide_used_voices_v1';
        let sgState = {};
        let hideUsedVoices = false;

        function loadCastingFilterState() {
            const defaults = {};
            VOICE_CATALOG_GROUPS.forEach(sg => { defaults[sg.id] = true; });
            try {
                const raw = localStorage.getItem(LS_SUBGROUPS_KEY);
                const parsed = raw ? JSON.parse(raw) : null;
                if (parsed && typeof parsed === 'object') {
                    sgState = Object.assign({}, defaults);
                    VOICE_CATALOG_GROUPS.forEach(sg => {
                        if (typeof parsed[sg.id] === 'boolean') sgState[sg.id] = parsed[sg.id];
                    });
                    if (!VOICE_CATALOG_GROUPS.some(sg => sgState[sg.id])) sgState = defaults;
                } else {
                    sgState = defaults;
                }
            } catch (e) {
                sgState = defaults;
            }
            if (Array.isArray(SERVER_DISABLED_SUBGROUPS)) {
                SERVER_DISABLED_SUBGROUPS.forEach(sgid => {
                    if (Object.prototype.hasOwnProperty.call(sgState, sgid)) sgState[sgid] = false;
                });
            }
            try {
                hideUsedVoices = localStorage.getItem(LS_HIDE_USED_KEY) === '1';
            } catch (e) {
                hideUsedVoices = false;
            }
        }

        function saveCastingFilterState() {
            try {
                localStorage.setItem(LS_SUBGROUPS_KEY, JSON.stringify(sgState));
                localStorage.setItem(LS_HIDE_USED_KEY, hideUsedVoices ? '1' : '0');
            } catch (e) {}
        }

        function isSubgroupEnabled(sgid) {
            return sgState[sgid] !== false;
        }

        function syncFilterControlsUI() {
            document.querySelectorAll('#subgroupChips .sg-chip').forEach(btn => {
                btn.classList.toggle('on', isSubgroupEnabled(btn.dataset.sg));
            });
            const cb = document.getElementById('hideUsedVoices');
            if (cb) cb.checked = hideUsedVoices;
        }

        function toggleSubgroup(sgid) {
            sgState[sgid] = !isSubgroupEnabled(sgid);
            saveCastingFilterState();
            syncFilterControlsUI();
            refreshCastingUI();
        }

        function setSubgroupPreset(mode) {
            VOICE_CATALOG_GROUPS.forEach(sg => {
                if (mode === 'all') sgState[sg.id] = true;
                else if (mode === 'base') sgState[sg.id] = !!sg.base;
                else if (mode === 'fantasy') sgState[sg.id] = !sg.base;
            });
            saveCastingFilterState();
            syncFilterControlsUI();
            refreshCastingUI();
        }

        function toggleHideUsed(checked) {
            hideUsedVoices = !!checked;
            saveCastingFilterState();
            refreshCastingUI();
        }

        function buildUsageMap(castSelects) {
            const usageMap = {};
            const add = (vid, rowId, label) => {
                if (!vid) return;
                if (!usageMap[vid]) usageMap[vid] = [];
                usageMap[vid].push({ rowId: rowId, label: label });
            };
            let hasNarratorRow = false;
            castSelects.forEach(sel => {
                const vid = sel.dataset.voice || sel.value;
                const label = sel.dataset.label || sel.dataset.char || '';
                if (label === 'Рассказчик') hasNarratorRow = true;
                add(vid, sel.dataset.rowId, label);
            });
            if (!hasNarratorRow && CURRENT_NARRATOR) {
                add(CURRENT_NARRATOR, '__narrator__', 'Рассказчик');
            }
            return usageMap;
        }

        function renderDupWrap(sel, myOthers, showSaved) {
            const wrap = sel.closest('td').querySelector('.cast-dup-wrap');
            if (!wrap) return;
            const parts = [];
            if (myOthers.length > 0) {
                parts.push('<span class="cast-dup-badge">⚠ дубль с: ' + escapeHtml(myOthers.map(o => o.label).join(', ')) + '</span>');
            }
            if (showSaved) {
                parts.push('<span class="cast-save-ok">✓ сохранено</span>');
            }
            wrap.innerHTML = parts.join('');
        }

        const _VOICE_BY_ID = {};
        const _GENDER_TOTALS = { male: 0, female: 0, neutral: 0 };
        VOICE_CATALOG_GROUPS.forEach(sg => {
            sg.voices.forEach(v => {
                _VOICE_BY_ID[v.id] = Object.assign({ sgId: sg.id, sgName: sg.name }, v);
                const g = (v.gender === 'male' || v.gender === 'female') ? v.gender : 'neutral';
                _GENDER_TOTALS[g] = (_GENDER_TOTALS[g] || 0) + 1;
            });
        });

        let hiddenGenders = new Set();
        try {
            const _hg = JSON.parse(localStorage.getItem('lenin_hidden_genders') || '[]');
            if (Array.isArray(_hg)) _hg.forEach(g => { if (g === 'male' || g === 'female' || g === 'neutral') hiddenGenders.add(g); });
        } catch (e) {}

        function isGenderVisible(gender) {
            const g = (gender === 'male' || gender === 'female') ? gender : 'neutral';
            return !hiddenGenders.has(g);
        }

        function applyGenderFilterUI() {
            ['male', 'female', 'neutral'].forEach(g => {
                const isOff = hiddenGenders.has(g);
                document.querySelectorAll('[data-gender-filter="' + g + '"]').forEach(btn => {
                    btn.classList.toggle('off', isOff);
                });
                document.querySelectorAll('[data-gcnt="' + g + '"]').forEach(sp => {
                    sp.textContent = String(_GENDER_TOTALS[g] || 0);
                });
            });
            document.querySelectorAll('.voice-item[data-gender], .voice-player-wrap[data-gender]').forEach(el => {
                el.classList.toggle('gender-hidden', !isGenderVisible(el.dataset.gender));
            });
            // Сбрасываем кэш раскрытых select, чтобы при следующем открытии применился фильтр пола
            document.querySelectorAll('.char-cast-select, .line-voice-select').forEach(sel => {
                if (document.activeElement !== sel) sel.dataset.hydrated = '0';
            });
            if (typeof refreshCastingUI === 'function') refreshCastingUI();
        }

        function toggleGenderFilter(g) {
            if (hiddenGenders.has(g)) {
                hiddenGenders.delete(g);
            } else {
                hiddenGenders.add(g);
            }
            try { localStorage.setItem('lenin_hidden_genders', JSON.stringify(Array.from(hiddenGenders))); } catch (e) {}
            applyGenderFilterUI();
        }

        function formatCastOptionLabel(v, others, sgOn, isSel) {
            const gIcon = v.gender === 'male' ? '👨 ' : (v.gender === 'female' ? '👩 ' : '⚪ ');
            const base = gIcon + v.name + ', ' + v.pitch;
            if (others && others.length > 0) {
                const names = others.length <= 2
                    ? others.map(o => o.label).join(', ')
                    : others[0].label + ' +' + (others.length - 1);
                return '● ' + base + ' [занят: ' + names + ']';
            }
            if (!sgOn && isSel) return base + ' [группа скрыта]';
            if (!isGenderVisible(v.gender) && isSel) return base + ' [пол скрыт]';
            return base;
        }

        function renderSingleCastOption(sel, curVid, myOthers) {
            const v = _VOICE_BY_ID[curVid];
            const opt = document.createElement('option');
            opt.value = curVid;
            opt.selected = true;
            if (v) {
                opt.textContent = formatCastOptionLabel(v, myOthers, isSubgroupEnabled(v.sgId), true);
            } else {
                opt.textContent = curVid;
            }
            sel.innerHTML = '';
            sel.appendChild(opt);
            sel.value = curVid;
            sel.dataset.hydrated = '0';
        }

        function hydrateCastSelect(sel, force) {
            if (!sel || (!force && sel.dataset.hydrated === '1')) return;
            const myRowId = sel.dataset.rowId;
            const curVid = sel.dataset.voice || sel.value;
            const usageMap = window._lastCastUsageMap || buildUsageMap(Array.from(document.querySelectorAll('.char-cast-select')));
            const frag = document.createDocumentFragment();
            VOICE_CATALOG_GROUPS.forEach(sg => {
                const sgOn = isSubgroupEnabled(sg.id);
                const opts = [];
                sg.voices.forEach(v => {
                    const isSel = (v.id === curVid);
                    const others = (usageMap[v.id] || []).filter(o => o.rowId !== myRowId);
                    if (!sgOn && !isSel) return;
                    if (!isGenderVisible(v.gender) && !isSel) return;
                    if (hideUsedVoices && others.length > 0 && !isSel) return;
                    const opt = document.createElement('option');
                    opt.value = v.id;
                    if (isSel) opt.selected = true;
                    opt.textContent = formatCastOptionLabel(v, others, sgOn, isSel);
                    opts.push(opt);
                });
                if (opts.length > 0) {
                    const og = document.createElement('optgroup');
                    og.label = sg.name;
                    opts.forEach(o => og.appendChild(o));
                    frag.appendChild(og);
                }
            });
            sel.innerHTML = '';
            sel.appendChild(frag);
            sel.value = curVid;
            sel.dataset.hydrated = '1';
        }

        function dehydrateCastSelect(sel) {
            if (!sel || sel.dataset.hydrated !== '1') return;
            const curVid = sel.value || sel.dataset.voice;
            sel.dataset.voice = curVid;
            const usageMap = window._lastCastUsageMap || {};
            const myOthers = (usageMap[curVid] || []).filter(o => o.rowId !== sel.dataset.rowId);
            renderSingleCastOption(sel, curVid, myOthers);
        }

        function hydrateLineVoiceSelect(sel) {
            if (!sel || sel.dataset.hydrated === '1') return;
            const curVid = sel.dataset.voice || sel.value;
            const frag = document.createDocumentFragment();
            VOICE_CATALOG_GROUPS.forEach(sg => {
                const sgOn = isSubgroupEnabled(sg.id);
                const opts = [];
                sg.voices.forEach(v => {
                    const isSel = (v.id === curVid);
                    if (!sgOn && !isSel) return;
                    if (!isGenderVisible(v.gender) && !isSel) return;
                    const opt = document.createElement('option');
                    opt.value = v.id;
                    if (isSel) opt.selected = true;
                    opt.textContent = v.name;
                    opts.push(opt);
                });
                if (opts.length > 0) {
                    const og = document.createElement('optgroup');
                    og.label = sg.name;
                    opts.forEach(o => og.appendChild(o));
                    frag.appendChild(og);
                }
            });
            sel.innerHTML = '';
            sel.appendChild(frag);
            sel.value = curVid;
            sel.dataset.hydrated = '1';
        }

        function dehydrateLineVoiceSelect(sel) {
            if (!sel || sel.dataset.hydrated !== '1') return;
            const curVid = sel.value || sel.dataset.voice;
            sel.dataset.voice = curVid;
            const v = _VOICE_BY_ID[curVid];
            const opt = document.createElement('option');
            opt.value = curVid;
            opt.selected = true;
            opt.textContent = v ? v.name : curVid;
            sel.innerHTML = '';
            sel.appendChild(opt);
            sel.value = curVid;
            sel.dataset.hydrated = '0';
        }

        function refreshCastingUI() {
            const castSelects = Array.from(document.querySelectorAll('.char-cast-select'));
            const usageMap = buildUsageMap(castSelects);

            // Сводка дублей
            const dupVoices = Object.keys(usageMap).filter(vid => usageMap[vid].length > 1);
            let dupRowCount = 0;
            castSelects.forEach(sel => {
                const curVid = sel.dataset.voice || sel.value;
                const myOthers = (usageMap[curVid] || []).filter(o => o.rowId !== sel.dataset.rowId);
                if (myOthers.length > 0) dupRowCount++;
            });
            const summary = document.getElementById('castDupSummary');
            if (summary) {
                if (dupVoices.length === 0) {
                    summary.textContent = 'Дублей голосов нет';
                    summary.className = 'cast-dup-summary ok';
                } else {
                    summary.textContent = '⚠ Совпадают голоса: ' + dupVoices.length + ' (строк: ' + dupRowCount + ')';
                    summary.className = 'cast-dup-summary warn';
                }
            }

            window._lastCastUsageMap = usageMap;

            // Ленивая сборка option: неактивные select держат ровно 1 текущий <option> (экономит ~21 000 DOM-узлов!)
            castSelects.forEach(sel => {
                const myRowId = sel.dataset.rowId;
                const curVid = sel.dataset.voice || sel.value;
                const myOthers = (usageMap[curVid] || []).filter(o => o.rowId !== myRowId);
                if (document.activeElement === sel && sel.dataset.hydrated === '1') {
                    hydrateCastSelect(sel, true);
                } else {
                    renderSingleCastOption(sel, curVid, myOthers);
                }
                sel.classList.toggle('is-dup', myOthers.length > 0);
                const hadSaved = !!(sel.closest('td').querySelector('.cast-save-ok'));
                renderDupWrap(sel, myOthers, hadSaved);
            });

            // Бейджи занятых голосов в каталоге (раздел 4)
            document.querySelectorAll('.badge-used-in-book').forEach(el => {
                el.style.display = 'none';
                el.textContent = '';
            });
            Object.keys(usageMap).forEach(vid => {
                const badge = document.getElementById('used-badge-' + vid);
                if (badge) {
                    const labels = usageMap[vid].map(o => o.label);
                    badge.textContent = 'в книге: ' + (labels.length <= 3 ? labels.join(', ') : labels.slice(0, 2).join(', ') + ' +' + (labels.length - 2));
                    badge.style.display = '';
                }
            });
            VOICE_CATALOG_GROUPS.forEach(sg => {
                const usedCount = sg.voices.filter(v => usageMap[v.id] && usageMap[v.id].length > 0).length;
                const sgBadge = document.getElementById('sg-used-' + sg.id);
                if (sgBadge && usedCount > 0) {
                    sgBadge.textContent = 'в книге: ' + usedCount;
                    sgBadge.style.display = '';
                }
            });
        }

        function syncScriptRowsVoice(charName, voice) {
            document.querySelectorAll('#scriptTableBody tr').forEach(tr => {
                if (tr.dataset.speaker === charName) {
                    const s = tr.querySelector('select');
                    if (s) s.value = voice;
                }
            });
        }

        function onCastVoiceChange(sel) {
            const prev = sel.dataset.voice;
            const next = sel.value;
            const charName = sel.dataset.char;
            if (!next || prev === next) return;

            sel.dataset.voice = next;
            _cancelCharPreview(charName, true);
            const sbox = sel.closest('td').querySelector('.cast-sample-box');
            if (sbox) { sbox.remove(); }
            const sbtn = sel.closest('td').querySelector('.cast-play');
            if (sbtn) { sbtn.textContent = '▶'; sbtn.classList.remove('on'); }
            syncScriptRowsVoice(charName, next);
            refreshCastingUI();

            fetch('/update_character_voice', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ character: charName, voice: next })
            }).then(r => r.json()).then(data => {
                if (!data.ok) throw new Error(data.error || 'Ошибка сохранения');
                const castSelects = Array.from(document.querySelectorAll('.char-cast-select'));
                const usageMap = buildUsageMap(castSelects);
                const myOthers = (usageMap[sel.dataset.voice] || []).filter(o => o.rowId !== sel.dataset.rowId);
                renderDupWrap(sel, myOthers, true);
                if (sel._savedTimer) clearTimeout(sel._savedTimer);
                sel._savedTimer = setTimeout(() => {
                    const okEl = sel.closest('td').querySelector('.cast-save-ok');
                    if (okEl) okEl.remove();
                }, 1800);
            }).catch(err => {
                sel.dataset.voice = prev;
                syncScriptRowsVoice(charName, prev);
                refreshCastingUI();
                alert('Не удалось сохранить голос: ' + (err && err.message ? err.message : err));
            });
        }

        function initCastingFilters() {
            loadCastingFilterState();
            syncFilterControlsUI();
            applyGenderFilterUI();
        }

        // Номер реплики берём из текущего положения строки: после удаления строк номера сдвигаются
        function lineIndex(el) {
            const tr = el.closest('tr');
            return Array.prototype.indexOf.call(tr.parentNode.children, tr);
        }

        function renumberLines() {
            document.querySelectorAll('#scriptTableBody tr').forEach((tr, i) => {
                const c = tr.querySelector('td.idx');
                if (c) c.textContent = i + 1;
            });
        }

        function postLine(url, payload) {
            return fetch(url, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(payload)
            }).then(r => r.json()).then(data => {
                if (!data.ok) alert(data.error || 'Не удалось сохранить, обнови страницу');
                return data;
            });
        }

        function updateLineText(el, text) {
            postLine('/update_script_line', { index: lineIndex(el), text: text });
        }

        function updateLineVoice(el, voice) {
            postLine('/update_script_line', { index: lineIndex(el), voice: voice });
        }

        function deleteLine(el) {
            if (!confirm('Удалить эту строку из сценария?')) return;
            const tr = el.closest('tr');
            postLine('/delete_script_line', { index: lineIndex(el) }).then(data => {
                if (data.ok) { tr.remove(); renumberLines(); }
            });
        }

        function toggleCategory(sgid) {
            fetch('/toggle_subgroup/' + encodeURIComponent(sgid), { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (!data.ok) {
                        alert(data.error || 'Не удалось переключить категорию');
                        return;
                    }
                    const details = document.querySelector('details.engine-group[data-subgroup="' + sgid + '"]');
                    const btn = document.getElementById('cat-toggle-' + sgid);
                    const offBadge = document.getElementById('sg-off-' + sgid);
                    if (btn) btn.classList.toggle('on', !!data.enabled);
                    if (details) details.classList.toggle('cat-disabled', !data.enabled);
                    if (offBadge) offBadge.style.display = data.enabled ? 'none' : '';
                    const excludedSet = new Set(data.excluded || []);
                    const sgObj = VOICE_CATALOG_GROUPS.find(g => g.id === sgid);
                    if (sgObj && Array.isArray(sgObj.voices)) {
                        sgObj.voices.forEach(v => {
                            const item = document.getElementById('voice-' + v.id);
                            const vbtn = document.getElementById('toggle-' + v.id);
                            const off = excludedSet.has(v.id);
                            if (item) item.classList.toggle('disabled', off);
                            if (vbtn) vbtn.classList.toggle('on', !off);
                        });
                    }
                    sgState[sgid] = !!data.enabled;
                    saveCastingFilterState();
                    syncFilterControlsUI();
                    refreshCastingUI();
                })
                .catch(err => {
                    alert('Не удалось переключить категорию: ' + (err && err.message ? err.message : err));
                });
        }

        let LIVE_QWEN_ONLY = {{ 'true' if live_qwen_only else 'false' }};

        function syncLiveQwenUI(locked) {
            LIVE_QWEN_ONLY = !!locked;
            const pbtn = document.getElementById('btnPresetLiveQwen');
            if (pbtn) {
                pbtn.classList.toggle('preset-live-active', LIVE_QWEN_ONLY);
                pbtn.textContent = LIVE_QWEN_ONLY ? '★ Только живые (Qwen): ВКЛ' : '★ Только живые (Qwen)';
            }
            ['silero', 'silero_cis'].forEach(sgid => {
                const details = document.querySelector('details.engine-group[data-subgroup="' + sgid + '"]');
                const offBadge = document.getElementById('sg-off-' + sgid);
                if (details) {
                    details.classList.toggle('cat-locked', LIVE_QWEN_ONLY);
                    if (LIVE_QWEN_ONLY) details.open = false;
                    details.querySelectorAll('.sg-cat-toggle, .voice-toggle, .btn-narrator').forEach(el => {
                        if (el.tagName === 'BUTTON') el.disabled = LIVE_QWEN_ONLY;
                    });
                }
                if (offBadge) {
                    offBadge.textContent = LIVE_QWEN_ONLY ? '🔒 БЛОК (Qwen)' : 'ВЫКЛ';
                }
            });
        }

        function applyVoicePreset(presetId, isToggle) {
            fetch('/voice_preset/' + encodeURIComponent(presetId), {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ toggle: !!isToggle })
            })
                .then(r => r.json())
                .then(data => {
                    if (!data.ok) {
                        alert(data.error || 'Не удалось применить пресет голосов');
                        return;
                    }
                    const disabledSet = new Set(data.disabled_subgroups || []);
                    const excludedSet = new Set(data.excluded || []);
                    VOICE_CATALOG_GROUPS.forEach(sgObj => {
                        const sgid = sgObj.id;
                        const enabled = !disabledSet.has(sgid);
                        const details = document.querySelector('details.engine-group[data-subgroup="' + sgid + '"]');
                        const btn = document.getElementById('cat-toggle-' + sgid);
                        const offBadge = document.getElementById('sg-off-' + sgid);
                        if (btn) btn.classList.toggle('on', enabled);
                        if (details) details.classList.toggle('cat-disabled', !enabled);
                        if (offBadge) offBadge.style.display = enabled ? 'none' : '';
                        if (Array.isArray(sgObj.voices)) {
                            sgObj.voices.forEach(v => {
                                const item = document.getElementById('voice-' + v.id);
                                const vbtn = document.getElementById('toggle-' + v.id);
                                const off = excludedSet.has(v.id);
                                if (item) item.classList.toggle('disabled', off);
                                if (vbtn) vbtn.classList.toggle('on', !off);
                            });
                        }
                        sgState[sgid] = enabled;
                    });
                    if (data.synth) {
                        document.querySelectorAll('input[name="synthRadio"]').forEach(r => {
                            r.checked = (r.value === data.synth);
                        });
                    }
                    if (data.narrator_switched && data.narrator) {
                        const nbName = document.getElementById('narratorBannerName');
                        const nbBadge = document.getElementById('narratorBannerBadge');
                        if (nbName) {
                            const gIcon = data.narrator_gender === 'female' ? '👩 Женский' : '👨 Мужской';
                            nbName.textContent = (data.narrator_name || data.narrator) + ' (' + gIcon + ')';
                        }
                        if (nbBadge) {
                            nbBadge.className = 'badge-engine ' + (data.narrator_engine || '');
                            nbBadge.textContent = data.narrator_group_name || '';
                        }
                        document.querySelectorAll('.btn-narrator').forEach(b => b.classList.remove('active'));
                        const activeBtn = document.getElementById('narrator-btn-' + data.narrator);
                        if (activeBtn) activeBtn.classList.add('active');
                    }
                    syncLiveQwenUI(!!data.live_qwen_only);
                    saveCastingFilterState();
                    syncFilterControlsUI();
                    refreshCastingUI();
                })
                .catch(err => {
                    alert('Не удалось применить пресет голосов: ' + (err && err.message ? err.message : err));
                });
        }

        function toggleVoice(vid) {
            fetch('/toggle/' + vid, { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (data.ok) {
                        const item = document.getElementById('voice-' + vid);
                        const toggle = document.getElementById('toggle-' + vid);
                        if (data.enabled) {
                            item.classList.remove('disabled');
                            toggle.classList.add('on');
                            if (data.subgroup && data.subgroup_enabled) {
                                const d = document.querySelector('details.engine-group[data-subgroup="' + data.subgroup + '"]');
                                const b = document.getElementById('cat-toggle-' + data.subgroup);
                                const off = document.getElementById('sg-off-' + data.subgroup);
                                if (d) d.classList.remove('cat-disabled');
                                if (b) b.classList.add('on');
                                if (off) off.style.display = 'none';
                                sgState[data.subgroup] = true;
                                saveCastingFilterState();
                                syncFilterControlsUI();
                                refreshCastingUI();
                            }
                        } else {
                            item.classList.add('disabled');
                            toggle.classList.remove('on');
                        }
                    } else {
                        alert(data.error);
                    }
                });
        }

        function setNarrator(vid) {
            fetch('/narrator/' + vid, { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (data.ok) location.reload();
                    else if (data.error) alert(data.error);
                });
        }

        function playSample(vid) {
            const container = document.getElementById('player-' + vid);
            if (container.innerHTML) {
                container.innerHTML = '';
                return;
            }
            mountCyberAudio(container, '/sample/' + encodeURIComponent(vid), { autoplay: true, fullWidth: true });
        }

        function _pauseOtherAudios(exceptAudio) {
            document.querySelectorAll('audio').forEach(a => {
                if (a !== exceptAudio && !a.paused) {
                    try { a.pause(); } catch (_) {}
                }
            });
        }

        function _anyCastAudioPlaying() {
            return Array.from(document.querySelectorAll('.cast-player audio, .cast-sample-box audio'))
                .some(a => !a.paused && !a.ended);
        }

        function _fmtAudioTime(sec) {
            if (!isFinite(sec) || sec < 0) return '0:00';
            const s = Math.floor(sec);
            return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
        }

        function mountCyberAudio(container, srcUrl, opts) {
            const o = opts || {};
            const wrap = document.createElement('div');
            wrap.className = 'cyber-audio' + (o.fullWidth ? ' full' : '');
            wrap.innerHTML =
                '<button type="button" class="cyber-audio-btn">▶ Слушать</button>'
                + '<div class="cyber-seek" title="Перемотка"><div class="cyber-seek-fill"></div></div>'
                + '<span class="cyber-time">0:00 / --:--</span>'
                + '<audio preload="metadata" style="display:none;"></audio>';
            container.appendChild(wrap);

            const btn = wrap.querySelector('.cyber-audio-btn');
            const seek = wrap.querySelector('.cyber-seek');
            const fill = wrap.querySelector('.cyber-seek-fill');
            const tm = wrap.querySelector('.cyber-time');
            const a = wrap.querySelector('audio');
            a.src = srcUrl;
            if (!o.rawSpeed) withReaderSpeed(a);

            function syncTime() {
                const dur = isFinite(a.duration) && a.duration > 0 ? a.duration : 0;
                const cur = isFinite(a.currentTime) ? a.currentTime : 0;
                tm.textContent = _fmtAudioTime(cur) + ' / ' + (dur ? _fmtAudioTime(dur) : '--:--');
                fill.style.width = dur ? Math.min(100, (cur / dur) * 100).toFixed(1) + '%' : '0%';
            }
            function syncBtn() {
                const playing = !a.paused && !a.ended;
                btn.textContent = playing ? '■ Пауза' : '▶ Слушать';
                btn.classList.toggle('playing', playing);
            }

            btn.addEventListener('click', () => {
                if (a.paused || a.ended) {
                    _pauseOtherAudios(a);
                    a.play().catch(() => {});
                } else {
                    a.pause();
                }
            });
            seek.addEventListener('click', ev => {
                if (!isFinite(a.duration) || a.duration <= 0) return;
                const rect = seek.getBoundingClientRect();
                const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
                a.currentTime = ratio * a.duration;
                syncTime();
            });
            a.addEventListener('loadedmetadata', syncTime);
            a.addEventListener('timeupdate', syncTime);
            a.addEventListener('play', () => {
                _pauseOtherAudios(a);
                syncBtn();
                if (o.onPlay) o.onPlay(a);
            });
            a.addEventListener('pause', () => {
                syncBtn();
                if (o.onPause) o.onPause(a);
            });
            a.addEventListener('ended', () => {
                syncBtn();
                syncTime();
                if (o.onEnded) o.onEnded(a);
            });
            a.addEventListener('error', () => {
                wrap.classList.add('err');
                tm.textContent = 'ОШИБКА АУДИО';
            });
            if (o.autoplay) {
                _pauseOtherAudios(a);
                a.play().catch(() => { syncBtn(); });
            }
            return a;
        }

        // Кастинг: ▶ у строки играет эталонный образец голоса в стиле CYBER-EDITION, не сбивая другие строки
        function playCastSample(btn) {
            const cell = btn.closest('td');
            const vid = cell.querySelector('select').value;
            const existing = cell.querySelector('.cast-sample-box');
            const wasSame = existing && existing.dataset.vid === vid;
            document.querySelectorAll('.cast-sample-box').forEach(b => b.remove());
            document.querySelectorAll('.cast-play').forEach(b => { b.textContent = '▶'; b.classList.remove('on'); });
            if (wasSame) return;
            _pauseOtherAudios(null);
            const sbox = document.createElement('div');
            sbox.className = 'cast-sample-box';
            sbox.dataset.vid = vid;
            const pbox = cell.querySelector('.cast-player');
            cell.insertBefore(sbox, pbox || null);
            btn.textContent = '■';
            btn.classList.add('on');
            mountCyberAudio(sbox, '/sample/' + encodeURIComponent(vid), {
                autoplay: true,
                onPlay: () => { btn.textContent = '■'; btn.classList.add('on'); },
                onPause: () => { btn.textContent = '▶'; btn.classList.remove('on'); },
                onEnded: () => { btn.textContent = '▶'; btn.classList.remove('on'); },
            });
        }

        const CHAR_PREVIEW_LINES = {{ char_preview_lines|tojson }};
        const charLineIdx = {};
        const previewReadyCache = {}; // "char:vid:lineIdx" -> response data d
        const previewJobs = {};      // charName -> { jobId, charName, vid, line, idxPos, total, cell, box, btn, lineKey, status, startedAt, estSec }
        const previewQueue = [];     // FIFO очередь имён персонажей на GPU
        let activePreviewChar = null;
        let previewSeq = 0;
        let previewAvgSec = 18;
        let previewTickTimer = null;
        let previewAnimFrame = 0;
        const _TERM_SPIN = ['◐', '◓', '◑', '◒'];

        function _fmtClock(sec) {
            const s = Math.max(0, Math.floor(sec));
            const mm = String(Math.floor(s / 60)).padStart(2, '0');
            const ss = String(s % 60).padStart(2, '0');
            return mm + ':' + ss;
        }

        function _asciiBar(ratio, width, overflow, frameIdx) {
            if (overflow) {
                const pos = frameIdx % (width - 4);
                let out = '';
                for (let i = 0; i < width; i++) {
                    if (i >= pos && i < pos + 3) out += '▓';
                    else if (i === pos - 1 || i === pos + 3) out += '▒';
                    else out += '░';
                }
                return '[' + out + ']';
            }
            const clamped = Math.max(0.05, Math.min(0.95, ratio));
            const filled = Math.round(clamped * width);
            let out = '';
            for (let i = 0; i < width; i++) {
                if (i < filled - 1) out += '▓';
                else if (i === filled - 1) out += '▒';
                else out += '░';
            }
            return '[' + out + ']';
        }

        function _renderJobTerminal(job) {
            if (!job || !job.box) return;
            const spin = _TERM_SPIN[previewAnimFrame % _TERM_SPIN.length];
            const nLabel = (job.idxPos + 1) + '/' + job.total;
            if (job.status === 'queued') {
                const qPos = previewQueue.indexOf(job.charName) + 1;
                const activeRem = activePreviewChar && previewJobs[activePreviewChar]
                    ? Math.max(3, Math.round(previewJobs[activePreviewChar].estSec - ((Date.now() - previewJobs[activePreviewChar].startedAt) / 1000)))
                    : 0;
                const waitEst = Math.max(5, Math.round(activeRem + Math.max(0, qPos - 1) * previewAvgSec));
                job.btn.textContent = '⏳ #' + qPos + ' (' + nLabel + ')';
                job.btn.classList.remove('on', 'busy', 'ready');
                job.btn.classList.add('queued');
                job.box.innerHTML =
                    '<div class="preview-term is-queued">'
                    + '<div class="preview-term-head"><span>[' + spin + '] В ОЧЕРЕДИ #' + qPos + ' // РЕПЛИКА ' + nLabel + '</span><span>ЖДАТЬ ~' + waitEst + ' с</span></div>'
                    + '<div class="preview-term-bar">[░░░░░░░░░░░░░░░░░░░░] WAIT_GPU · можно назначать другие роли</div>'
                    + '<div class="preview-quote">«' + escapeHtml(job.line.snippet) + '»</div>'
                    + '</div>';
                return;
            }
            if (job.status === 'synth') {
                const elapsed = (Date.now() - job.startedAt) / 1000;
                const est = Math.max(6, job.estSec || previewAvgSec);
                const over = elapsed > est;
                const pct = over ? 95 : Math.min(95, Math.max(5, Math.round((elapsed / est) * 100)));
                const rem = Math.max(1, Math.ceil(est - elapsed));
                const bar = _asciiBar(elapsed / est, 20, over, previewAnimFrame);
                const rightTxt = over ? ('ПРОШЛО ' + _fmtClock(elapsed) + ' · ПРОГРЕВ GPU') : ('ПРОШЛО ' + _fmtClock(elapsed) + ' · ОСТАЛОСЬ ~' + rem + ' с');
                const barTail = over ? '  НЕ ЗАВИСЛО · ЖДЁМ GPU' : (' ' + String(pct).padStart(2, ' ') + '%  GPU:LAPTOP');
                job.btn.textContent = spin + ' ' + nLabel + ' (' + Math.floor(elapsed) + 'с)';
                job.btn.classList.remove('on', 'queued', 'ready');
                job.btn.classList.add('busy');
                job.box.innerHTML =
                    '<div class="preview-term">'
                    + '<div class="preview-term-head"><span>[' + spin + '] NEURAL SYNTH ' + nLabel + ' <span class="preview-term-blk">█</span></span><span>' + rightTxt + '</span></div>'
                    + '<div class="preview-term-bar">' + bar + barTail + '</div>'
                    + '<div class="preview-quote">«' + escapeHtml(job.line.snippet) + '»</div>'
                    + '</div>';
            }
        }

        function _ensurePreviewTicker() {
            if (previewTickTimer) return;
            previewTickTimer = setInterval(() => {
                previewAnimFrame++;
                let anyActive = false;
                if (activePreviewChar && previewJobs[activePreviewChar] && previewJobs[activePreviewChar].status === 'synth') {
                    _renderJobTerminal(previewJobs[activePreviewChar]);
                    anyActive = true;
                }
                previewQueue.forEach(ch => {
                    if (previewJobs[ch] && previewJobs[ch].status === 'queued') {
                        _renderJobTerminal(previewJobs[ch]);
                        anyActive = true;
                    }
                });
                if (!anyActive) {
                    clearInterval(previewTickTimer);
                    previewTickTimer = null;
                }
            }, 180);
        }

        function _cancelCharPreview(charName, clearBox) {
            const qIdx = previewQueue.indexOf(charName);
            if (qIdx >= 0) previewQueue.splice(qIdx, 1);
            const job = previewJobs[charName];
            if (job) {
                delete previewJobs[charName];
                if (job.btn) {
                    job.btn.textContent = '▶ Реплика';
                    job.btn.classList.remove('on', 'busy', 'queued', 'ready');
                }
                if (clearBox && job.box) {
                    job.box.innerHTML = '';
                    job.box.dataset.lineKey = '';
                }
            }
            if (activePreviewChar === charName) {
                activePreviewChar = null;
            }
        }

        function _pumpPreviewQueue() {
            if (activePreviewChar) return;
            while (previewQueue.length) {
                const nextChar = previewQueue.shift();
                const job = previewJobs[nextChar];
                if (!job || job.status !== 'queued') continue;
                activePreviewChar = nextChar;
                job.status = 'synth';
                job.startedAt = Date.now();
                _renderJobTerminal(job);
                _ensurePreviewTicker();

                const myId = job.jobId;
                fetch('/preview_character_voice', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ character: job.charName, voice: job.vid, line_index: job.line.index })
                }).then(r => r.json()).then(d => {
                    if (activePreviewChar === job.charName) activePreviewChar = null;
                    const cur = previewJobs[job.charName];
                    if (!cur || cur.jobId !== myId) {
                        _pumpPreviewQueue();
                        return;
                    }
                    if (!d.ok) {
                        cur.status = 'error';
                        cur.btn.textContent = '▶ Реплика';
                        cur.btn.classList.remove('on', 'busy', 'queued', 'ready');
                        cur.box.dataset.lineKey = '';
                        cur.box.innerHTML = '<div class="preview-fallback">Ошибка: ' + escapeHtml(d.error || 'не удалось озвучить') + '</div>';
                        _pumpPreviewQueue();
                        return;
                    }
                    if (!d.from_cache && typeof d.elapsed_s === 'number' && d.elapsed_s >= 1.5 && d.elapsed_s <= 120) {
                        previewAvgSec = Math.round(previewAvgSec * 0.4 + d.elapsed_s * 0.6);
                    }
                    previewReadyCache[cur.charName + ':' + cur.vid + ':' + cur.line.index] = d;
                    _renderReadyPreview(cur, d, !_anyCastAudioPlaying());
                    _pumpPreviewQueue();
                }).catch(err => {
                    if (activePreviewChar === job.charName) activePreviewChar = null;
                    const cur = previewJobs[job.charName];
                    if (cur && cur.jobId === myId) {
                        cur.status = 'error';
                        cur.btn.textContent = '▶ Реплика';
                        cur.btn.classList.remove('on', 'busy', 'queued', 'ready');
                        cur.box.dataset.lineKey = '';
                        cur.box.innerHTML = '<div class="preview-fallback">Ошибка сети: ' + escapeHtml(String(err)) + '</div>';
                    }
                    _pumpPreviewQueue();
                });
                return;
            }
        }

        function _renderReadyPreview(cur, d, shouldAuto) {
            cur.status = 'ready';
            const nLabel = (cur.idxPos + 1) + '/' + cur.total;
            const durTxt = (typeof d.elapsed_s === 'number' && !d.from_cache) ? (' · ' + d.elapsed_s + ' с') : '';
            cur.box.innerHTML = '';
            const card = document.createElement('div');
            card.className = 'preview-card';
            cur.box.appendChild(card);

            const playerHost = document.createElement('div');
            card.appendChild(playerHost);
            mountCyberAudio(playerHost, encodeURI(d.audio_url), {
                autoplay: !!shouldAuto,
                onPlay: () => { cur.btn.textContent = '■ ' + nLabel; cur.btn.classList.add('on'); },
                onPause: () => { if (cur.status === 'ready') { cur.btn.textContent = '▶ ' + nLabel + ' ✓'; cur.btn.classList.remove('on'); } },
                onEnded: () => { if (cur.status === 'ready') { cur.btn.textContent = '▶ ' + nLabel + ' ✓'; cur.btn.classList.remove('on'); } },
            });

            if (cur.total > 1) {
                const lines = CHAR_PREVIEW_LINES[cur.charName] || [];
                const bar = document.createElement('div');
                bar.className = 'preview-lines-bar';
                const lbl = document.createElement('span');
                lbl.style.color = 'var(--muted)';
                lbl.textContent = 'Реплики:';
                bar.appendChild(lbl);
                for (let i = 0; i < cur.total; i++) {
                    const nb = document.createElement('button');
                    nb.type = 'button';
                    const isCached = !!(lines[i] && previewReadyCache[cur.charName + ':' + cur.vid + ':' + lines[i].index]);
                    nb.className = 'preview-line-num' + (i === cur.idxPos ? ' active' : '') + (isCached ? ' cached' : '');
                    nb.textContent = (i + 1) + (isCached ? '✓' : '');
                    nb.title = isCached ? ('Прослушать реплику #' + (i + 1) + ' (уже готова)') : ('Сгенерировать реплику #' + (i + 1) + ' этим голосом');
                    nb.addEventListener('click', () => pickCharLine(cur.btn, i));
                    bar.appendChild(nb);
                }
                const nextIdx = (cur.idxPos + 1) % cur.total;
                const nextCached = !!(lines[nextIdx] && previewReadyCache[cur.charName + ':' + cur.vid + ':' + lines[nextIdx].index]);
                const nextBtn = document.createElement('button');
                nextBtn.type = 'button';
                nextBtn.className = 'preview-next-btn';
                nextBtn.textContent = nextCached ? ('▶ Реплика ' + (nextIdx + 1) + '/' + cur.total + ' ✓') : ('↻ Сгенерировать ' + (nextIdx + 1) + '/' + cur.total + ' →');
                nextBtn.addEventListener('click', () => pickCharLine(cur.btn, nextIdx));
                bar.appendChild(nextBtn);
                card.appendChild(bar);
            }

            const meta = document.createElement('div');
            meta.className = 'preview-meta ok';
            meta.textContent = '✓ Реплика ' + nLabel + ' · ' + (d.engine_label || d.synth || '') + durTxt + (d.from_cache ? ' · из кэша' : ' · готово');
            card.appendChild(meta);

            const quote = document.createElement('div');
            quote.className = 'preview-quote';
            quote.textContent = '«' + (d.text || cur.line.snippet) + '»';
            card.appendChild(quote);

            if (d.fallback_note) {
                const fb = document.createElement('div');
                fb.className = 'preview-fallback';
                fb.textContent = d.fallback_note;
                card.appendChild(fb);
            }

            cur.btn.textContent = shouldAuto ? ('■ ' + nLabel) : ('▶ ' + nLabel + ' ✓');
            cur.btn.classList.remove('busy', 'queued');
            cur.btn.classList.toggle('on', !!shouldAuto);
            cur.btn.classList.add('ready');
        }

        function pickCharLine(btn, idxPos) {
            const charName = btn.dataset.char;
            charLineIdx[charName] = idxPos;
            playCharLine(btn, true);
        }

        function playCharLine(btn, forcePlay) {
            const cell = btn.closest('td');
            const charName = btn.dataset.char;
            const lines = CHAR_PREVIEW_LINES[charName] || [];
            if (!lines.length) return;
            const sel = cell.querySelector('select');
            const vid = sel ? sel.value : '';
            const idxPos = (charLineIdx[charName] || 0) % lines.length;
            const line = lines[idxPos];
            const box = cell.querySelector('.cast-player');
            const lineKey = vid + ':' + line.index;
            const existing = previewJobs[charName];

            // Повторное нажатие на ту же строку во время синтеза/очереди отменяет ТОЛЬКО эту строку
            if (!forcePlay && existing && existing.lineKey === lineKey) {
                if (existing.status === 'queued' || existing.status === 'synth') {
                    _cancelCharPreview(charName, true);
                    _pumpPreviewQueue();
                    return;
                }
                if (existing.status === 'ready') {
                    const a = box.querySelector('audio');
                    if (a) {
                        if (a.paused) { _pauseOtherAudios(a); a.play().catch(() => {}); }
                        else { a.pause(); }
                        return;
                    }
                }
            }

            // Отменяем прошлый запрос только для ЭТОГО персонажа (другие персонажи продолжают синтез!)
            _cancelCharPreview(charName, false);
            box.dataset.lineKey = lineKey;
            const job = {
                jobId: ++previewSeq,
                charName: charName,
                vid: vid,
                line: line,
                idxPos: idxPos,
                total: lines.length,
                cell: cell,
                box: box,
                btn: btn,
                lineKey: lineKey,
                status: 'queued',
                startedAt: 0,
                estSec: previewAvgSec,
            };
            previewJobs[charName] = job;
            const cachedResp = previewReadyCache[charName + ':' + vid + ':' + line.index];
            if (cachedResp) {
                _renderReadyPreview(job, Object.assign({}, cachedResp, { from_cache: true }), true);
                return;
            }
            previewQueue.push(charName);
            _renderJobTerminal(job);
            _ensurePreviewTicker();
            _pumpPreviewQueue();
        }

        function nextCharLine(btn) {
            const charName = btn.dataset.char;
            const lines = CHAR_PREVIEW_LINES[charName] || [];
            if (!lines.length) return;
            charLineIdx[charName] = ((charLineIdx[charName] || 0) + 1) % lines.length;
            const playBtn = btn.closest('td').querySelector('.cast-line-play');
            if (playBtn) playCharLine(playBtn, true);
        }

        function toggleVoiceRole(vid, roleId) {
            const row = document.getElementById('roles-' + vid);
            if (!row) return;
            const chip = row.querySelector('.role-chip[data-role="' + roleId + '"]');
            if (!chip) return;
            const wasOn = chip.classList.contains('on');
            chip.classList.toggle('on', !wasOn);
            const active = Array.from(row.querySelectorAll('.role-chip.on')).map(b => b.dataset.role);
            const manualTag = document.getElementById('roles-manual-' + vid);
            if (manualTag) manualTag.style.display = active.length ? 'none' : '';
            fetch('/set_voice_roles', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ voice: vid, roles: active })
            }).then(r => r.json()).then(d => {
                if (!d.ok) throw new Error(d.error || 'Не удалось сохранить допуск');
            }).catch(err => {
                chip.classList.toggle('on', wasOn);
                const reverted = Array.from(row.querySelectorAll('.role-chip.on')).map(b => b.dataset.role);
                if (manualTag) manualTag.style.display = reverted.length ? 'none' : '';
                alert('Ошибка: ' + (err && err.message ? err.message : err));
            });
        }

        const VOICE_TAG_LIMITS = {{ voice_tag_limits|tojson }};
        const VOICE_ARCH_TAGS = {{ voice_arch_tags|tojson }};
        const VOICE_AGE_ORDER = ['ребёнок', 'подросток', 'молодой', 'зрелый', 'пожилой', 'древний'];
        const VOICE_TAG_GROUPS_LIST = {{ voice_tag_groups_js|tojson }};
        const VOICE_TAG_HINTS = {{ voice_tag_hints|tojson }};
        const VOICE_AXIS_HELP = {{ voice_axis_help|tojson }};
        const ALL_PRESET_TAGS_SET = new Set({{ all_preset_tags|tojson }});
        const VOICE_META_INIT = {{ voice_meta_init_js|tojson }};

        let _metaPickSeq = 1;
        function refreshMetaTagCounters(box) {
            if (!box) return;
            Object.keys(VOICE_TAG_LIMITS).forEach(bucket => {
                const lim = VOICE_TAG_LIMITS[bucket];
                const allBtns = Array.from(box.querySelectorAll('.meta-tag-chip[data-bucket="' + bucket + '"]'));
                const onCount = allBtns.filter(b => b.classList.contains('on')).length;
                const cntEl = box.querySelector('.tag-counter[data-counter="' + bucket + '"]');
                if (cntEl) {
                    cntEl.textContent = onCount + ' / ' + lim;
                    cntEl.classList.toggle('full', onCount >= lim);
                }
                allBtns.forEach(b => {
                    b.classList.toggle('limit-reached', lim > 1 && onCount >= lim && !b.classList.contains('on'));
                    if (bucket === 'archetype') b.classList.remove('is-primary');
                });
                if (bucket === 'archetype') {
                    const picked = allBtns.filter(b => b.classList.contains('on'))
                        .sort((a, b) => (parseInt(a.dataset.pickOrder || '999999', 10) - parseInt(b.dataset.pickOrder || '999999', 10)));
                    if (picked.length) picked[0].classList.add('is-primary');
                }
            });
        }

        function toggleMetaTag(btn) {
            const box = btn.closest('.voice-meta-edit');
            if (!box) { btn.classList.toggle('on'); return; }
            const bucket = btn.dataset.bucket || 'archetype';
            const lim = VOICE_TAG_LIMITS[bucket] || 99;
            const warn = box.querySelector('.meta-limit-warn');
            if (btn.classList.contains('on')) {
                btn.classList.remove('on');
                if (warn) warn.textContent = '';
                refreshMetaTagCounters(box);
                return;
            }
            const others = Array.from(box.querySelectorAll('.meta-tag-chip[data-bucket="' + bucket + '"].on'));
            if (lim === 1) {
                others.forEach(b => b.classList.remove('on'));
                btn.classList.add('on');
                if (warn) warn.textContent = '';
            } else if (others.length >= lim) {
                if (warn) warn.textContent = 'Лимит: макс. ' + lim + ' - сначала снимите лишнее';
                return;
            } else {
                if (bucket === 'age' && others.length === 1) {
                    const i1 = VOICE_AGE_ORDER.indexOf(others[0].dataset.tag);
                    const i2 = VOICE_AGE_ORDER.indexOf(btn.dataset.tag);
                    if (i1 >= 0 && i2 >= 0 && Math.abs(i1 - i2) > 1) {
                        if (warn) warn.textContent = 'Возраст: можно выбрать только 2 соседние ступени (напр. молодой + зрелый)';
                        return;
                    }
                }
                btn.classList.add('on');
                btn.dataset.pickOrder = String(_metaPickSeq++);
                if (warn) warn.textContent = '';
            }
            refreshMetaTagCounters(box);
        }

        function toggleMetaHelp(btn, helpKey) {
            const box = btn.closest('.voice-meta-edit');
            if (!box) return;
            const panel = box.querySelector('.axis-help-box[data-help-for="' + helpKey + '"]');
            if (!panel) return;
            const opening = !panel.classList.contains('open');
            panel.classList.toggle('open', opening);
            btn.classList.toggle('open', opening);
        }

        function _escAttr(s) {
            return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        }

        function buildVoiceMetaEdit(vid) {
            const meta = VOICE_META_INIT[vid] || { tags: [], desc: '' };
            const curTags = Array.isArray(meta.tags) ? meta.tags : [];
            const curSet = new Set(curTags);
            const archSet = new Set(VOICE_ARCH_TAGS);
            const firstArch = curTags.find(t => archSet.has(t)) || null;
            const customTags = curTags.filter(t => !ALL_PRESET_TAGS_SET.has(t));
            const SEC_TITLES = {
                polarity: '1 · Полярность / характер',
                comedy: '2 · Комизм (отдельно от полярности)',
                modes: '3 · Жанровый режим',
                archetype: '4 · Архетип 4×4 (1-й = ★ Основной, до 1 запасного)',
                age: '5 · Возраст (1-2 соседних)',
                register: '6 · Регистр речи (0-1)',
                timbre: '7 · Физика тембра (0-2)',
                mass: '8 · Масса голоса',
                brightness: '9 · Яркость / заметность',
                speech: '10 · Особенности речи (0-1)'
            };
            let html = '<input type="text" class="field" style="width:100%;font-size:11.5px;margin-bottom:6px;" id="meta-desc-' + _escAttr(vid) + '" value="' + _escAttr(meta.desc || '') + '" data-orig-desc="' + _escAttr(meta.desc || '') + '" placeholder="Описание для режиссёра кастинга (оставь прежним или пустым для автообновления)">';
            let prevLayer = '';
            VOICE_TAG_GROUPS_LIST.forEach(tg => {
                const curLayer = tg.layer || 'archetype';
                const curBucket = curLayer === 'archetype' ? 'archetype' : tg.id;
                const helpKey = curLayer === 'archetype' ? 'archetype' : tg.id;
                if (curLayer !== prevLayer) {
                    prevLayer = curLayer;
                    const ah = VOICE_AXIS_HELP[helpKey];
                    const lim = VOICE_TAG_LIMITS[curBucket] || 99;
                    html += '<div class="tag-layer-sep">' + _escAttr(SEC_TITLES[curLayer] || tg.name)
                        + ' <span class="tag-counter" data-counter="' + _escAttr(curBucket) + '">0 / ' + lim + '</span>'
                        + (Array.isArray(ah) && ah.length ? '<button type="button" class="help-toggle" title="Подсказка по категории" onclick="toggleMetaHelp(this, \\'' + _escAttr(helpKey) + '\\')">?</button>' : '')
                        + (curLayer === 'archetype' ? '<span class="hint meta-limit-warn" style="color:var(--amber);margin-left:8px;text-transform:none;letter-spacing:0;"></span>' : '')
                        + '</div>';
                    if (Array.isArray(ah) && ah.length) {
                        html += '<div class="axis-help-box" data-help-for="' + _escAttr(helpKey) + '"><ul>' + ah.map(it => '<li>' + _escAttr(it) + '</li>').join('') + '</ul></div>';
                    }
                }
                html += '<div class="row" style="gap:4px;flex-wrap:wrap;margin-bottom:4px;">';
                if (curLayer === 'archetype') {
                    html += '<span class="roles-label" style="min-width:165px;">' + _escAttr(tg.name) + ':</span>';
                }
                tg.tags.forEach(t => {
                    const isOn = curSet.has(t);
                    const isPrim = (curLayer === 'archetype' && t === firstArch);
                    html += '<button type="button" class="role-chip meta-tag-chip' + (isOn ? ' on' : '') + (isPrim ? ' is-primary' : '') + '" data-vid="' + _escAttr(vid) + '" data-tag="' + _escAttr(t) + '" data-bucket="' + _escAttr(curBucket) + '"' + (isPrim ? ' data-pick-order="0"' : '') + ' title="' + _escAttr(VOICE_TAG_HINTS[t] || '') + '" onclick="toggleMetaTag(this)">' + _escAttr(t) + '</button>';
                });
                html += '</div>';
            });
            html += '<div class="row" style="gap:6px;margin-top:6px;">'
                + '<input type="text" class="field" style="flex:1;font-size:11.5px;" id="meta-custom-tags-' + _escAttr(vid) + '" value="' + _escAttr(customTags.join(', ')) + '" placeholder="Свои теги через запятую">'
                + '<button type="button" class="btn-action-small" onclick="saveVoiceMeta(\\'' + _escAttr(vid) + '\\')">Сохранить</button>'
                + '<span class="hint" id="meta-msg-' + _escAttr(vid) + '"></span>'
                + '</div>';
            return html;
        }

        function toggleVoiceMetaEdit(vid) {
            const box = document.getElementById('meta-edit-' + vid);
            if (!box) return;
            const opening = (box.style.display === 'none' || !box.style.display);
            if (opening && box.dataset.rendered !== '1') {
                box.innerHTML = buildVoiceMetaEdit(vid);
                box.dataset.rendered = '1';
            }
            box.style.display = opening ? 'block' : 'none';
            if (opening) refreshMetaTagCounters(box);
        }

        function saveVoiceMeta(vid) {
            const box = document.getElementById('meta-edit-' + vid);
            const msg = document.getElementById('meta-msg-' + vid);
            if (!box) return;
            const preset = Array.from(box.querySelectorAll('.meta-tag-chip.on')).sort((a, b) => {
                if (a.dataset.bucket === 'archetype' && b.dataset.bucket === 'archetype') {
                    return parseInt(a.dataset.pickOrder || '999999', 10) - parseInt(b.dataset.pickOrder || '999999', 10);
                }
                return 0;
            }).map(b => b.dataset.tag);
            const customEl = document.getElementById('meta-custom-tags-' + vid);
            const custom = customEl ? customEl.value.split(',').map(s => s.trim()).filter(Boolean) : [];
            const descEl = document.getElementById('meta-desc-' + vid);
            const rawDesc = descEl ? descEl.value.trim() : '';
            const origDesc = descEl ? (descEl.dataset.origDesc || '').trim() : '';
            const desc = (rawDesc === origDesc) ? '' : rawDesc;
            if (msg) { msg.textContent = 'Сохраняю...'; msg.style.color = 'var(--cyan)'; }
            fetch('/set_voice_meta', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ voice: vid, tags: preset.concat(custom), desc: desc })
            }).then(r => r.json()).then(d => {
                if (!d.ok) throw new Error(d.error || 'Не удалось сохранить');
                const descView = document.getElementById('voice-desc-' + vid);
                if (descView && d.desc !== undefined) descView.textContent = d.desc;
                if (descEl && d.desc !== undefined) { descEl.value = d.desc; descEl.dataset.origDesc = d.desc; }
                VOICE_META_INIT[vid] = { tags: d.tags || [], desc: d.desc !== undefined ? d.desc : (VOICE_META_INIT[vid] ? VOICE_META_INIT[vid].desc : '') };
                const tagsView = document.getElementById('voice-tags-view-' + vid);
                if (tagsView) {
                    const escHtml = s => String(s || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
                    const _archSet = new Set(VOICE_ARCH_TAGS);
                    let _apDone = false;
                    const pills = (d.tags || []).map(t => {
                        if (!_apDone && _archSet.has(t)) { _apDone = true; return '<span class="badge-tag primary-arch">★ ' + escHtml(t) + '</span>'; }
                        return '<span class="badge-tag">' + escHtml(t) + '</span>';
                    }).join('');
                    tagsView.innerHTML = pills + '<button type="button" class="btn-action-small" style="font-size:10.5px;padding:1px 7px;" onclick="toggleVoiceMetaEdit(\\'' + vid + '\\')">&#127991; Теги / описание</button>';
                }
                if (msg) { msg.textContent = 'Сохранено'; msg.style.color = 'var(--green)'; }
            }).catch(err => {
                if (msg) { msg.textContent = err && err.message ? err.message : String(err); msg.style.color = 'var(--red)'; }
            });
        }

        function playJingle(style) {
            const container = document.getElementById('jingle-player-' + style);
            if (container.innerHTML) {
                container.innerHTML = '';
                return;
            }
            mountCyberAudio(container, '/sample_jingle/' + encodeURIComponent(style), { autoplay: true, fullWidth: true, rawSpeed: true });
        }

        function startSynthesis() {
            const btn = document.getElementById('btnStart');
            btn.disabled = true;
            btn.textContent = 'Запуск...';

            fetch('/start', { method: 'POST' })
                .then(r => r.json())
                .then(data => {
                    if (data.ok) {
                        document.getElementById('progressCard').style.display = '';
                        document.getElementById('downloadArea').style.display = 'none';
                        pollProgress();
                    } else {
                        alert('Ошибка: ' + data.error);
                        btn.disabled = false;
                        btn.textContent = 'Начать озвучку';
                    }
                });
        }

        function pollProgress() {
            if (pollTimer) clearTimeout(pollTimer);

            fetch('/progress')
                .then(r => r.json())
                .then(data => {
                    const bar = document.getElementById('progressBar');
                    const badge = document.getElementById('statusBadge');
                    const logBox = document.getElementById('logBox');
                    const btn = document.getElementById('btnStart');

                    bar.style.width = data.percent + '%';
                    badge.textContent = data.stage + (data.eta ? ', осталось ' + data.eta : '');

                    const cancelBtn = document.getElementById('btnCancel');
                    if (cancelBtn) cancelBtn.style.display = data.running ? '' : 'none';
                    if (data.running || data.lines.length) document.getElementById('progressCard').style.display = '';
                    const banner = document.getElementById('runBanner');
                    banner.style.display = data.running ? '' : 'none';
                    document.getElementById('runBannerText').textContent = badge.textContent;
                    if (data.running) {
                        badge.className = 'status-badge status-running';
                        btn.disabled = true;
                        btn.textContent = 'Идёт озвучка (' + data.percent + '%' + (data.eta ? ', ' + data.eta : '') + ')...';
                    } else {
                        badge.className = 'status-badge status-idle';
                        btn.disabled = !HAS_BOOK;
                        btn.textContent = 'Начать озвучку';
                    }

                    logBox.innerHTML = data.lines.map(line => {
                        let cls = '';
                        if (line.includes('ГОТОВО') || line.includes('M4B ГОТОВ') || line.includes('MP3 ГОТОВ')) cls = 'highlight';
                        if (line.includes('ОШИБКА')) cls = 'error';
                        return `<div class="log-line ${cls}">${escapeHtml(line)}</div>`;
                    }).join('');
                    logBox.scrollTop = logBox.scrollHeight;

                    if (!data.running && (data.result_mp3 || data.result_m4b)) {
                        const area = document.getElementById('downloadArea');
                        const buttons = document.getElementById('downloadButtons');
                        area.style.display = '';
                        let html = '';
                        if (data.result_mp3) html += `<a href="/download/mp3" class="btn-download">🎵 Скачать MP3</a>`;
                        if (data.result_m4b) html += `<a href="/download/m4b" class="btn-download m4b">📚 Скачать M4B (с главами)</a>`;
                        buttons.innerHTML = html;
                    }

                    if (data.running) {
                        pollTimer = setTimeout(pollProgress, 1500);
                    }
                });
        }

        function escapeHtml(text) {
            const div = document.createElement('div');
            div.textContent = text;
            return div.innerHTML;
        }

        // Состояние озвучки берём с сервера при каждом открытии страницы, а не только из её HTML:
        // браузер, восстанавливая вкладку после закрытия, может показать старую копию страницы
        initCastingFilters();
        syncLiveQwenUI(LIVE_QWEN_ONLY);
        pollProgress();
        window.addEventListener('pageshow', e => { if (e.persisted) pollProgress(); });
        document.addEventListener('visibilitychange', () => { if (!document.hidden) pollProgress(); });
        {% if is_analyzing %}
        waitAnalysis();
        {% endif %}
    </script>
</body>
</html>
"""

# ═══════════════════════════════════════════════════════════════════════════
# Состояние веба: сохраняется в data/web_state.json, задания выполняет worker
# ═══════════════════════════════════════════════════════════════════════════
STATE_FILE = os.path.join(config.DATA_DIR, "web_state.json")
PERSISTED = ("file", "file_name", "narrator", "excluded", "disabled_subgroups", "export_format", "jingle_style", "speed", "analysis_mode",
             "analysis_job", "synth_job", "loaded_analysis", "import_note", "series", "universe", "synth", "live_qwen_only", "moods")
_state_lock = threading.RLock()


def _default_live_narrator() -> str:
    """Живой Qwen-рассказчик по умолчанию, когда Silero заблокирован."""
    if "wtc_narrator" in config.VOICE_CATALOG:
        return "wtc_narrator"
    for vid, info in config.VOICE_CATALOG.items():
        if info.get("subgroup") == "narrators" and info.get("qwen"):
            return vid
    for vid, info in config.VOICE_CATALOG.items():
        if info.get("qwen") and not info.get("rvc"):
            return vid
    return config.DEFAULT_NARRATOR_VOICE


def save_state() -> None:
    with _state_lock:
        data = {k: (sorted(list(state[k])) if isinstance(state.get(k), set) else state.get(k)) for k in PERSISTED}
        tmp = f"{STATE_FILE}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, STATE_FILE)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise


def load_state() -> None:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        print(f"[Web] Не удалось прочитать состояние: {e}", flush=True)
        return
    state.update({k: saved[k] for k in PERSISTED if k in saved})
    state["excluded"] = {v for v in (state.get("excluded") or []) if v in config.VOICE_CATALOG}
    state["disabled_subgroups"] = {sg for sg in (state.get("disabled_subgroups") or []) if sg in config.VOICE_SUBGROUPS}
    state["speed"] = config.normalize_speed(state.get("speed", config.DEFAULT_SPEED))
    if state.get("synth") not in config.SYNTH_ENGINES:
        state["synth"] = "espeech"
    if "live_qwen_only" in saved:
        state["live_qwen_only"] = bool(saved["live_qwen_only"])
    else:
        state["live_qwen_only"] = {"silero", "silero_cis"}.issubset(state["disabled_subgroups"])
    if state.get("narrator") not in config.VOICE_CATALOG:
        state["narrator"] = config.DEFAULT_NARRATOR_VOICE
    if _is_silero_locked() and _is_silero_voice(state["narrator"]):
        state["narrator"] = _default_live_narrator()
    if state.get("file") and os.path.exists(_script_path(state["file"])):
        _load_script_into_state(_script_path(state["file"]))


def _script_path(book: str) -> str:
    return os.path.join(config.OUTPUT_DIR, f"{os.path.splitext(os.path.basename(book))[0]}_script.json")


def _load_script_into_state(script_path: str) -> None:
    with open(script_path, "r", encoding="utf-8") as sf:
        script_data = json.load(sf)
    state["script"] = script_data
    counts = {}
    for item in script_data:
        spk = item.get("speaker") or "Рассказчик"
        counts[spk] = counts.get(spk, 0) + 1
    role_counts = {}
    for item in script_data:
        spk = item.get("speaker") or "Рассказчик"
        r = item.get("role")
        if r and r != "human":
            role_counts.setdefault(spk, {})[r] = role_counts.get(spk, {}).get(r, 0) + 1
    char_list = []
    for item in script_data:
        spk = item.get("speaker") or "Рассказчик"
        if not any(c["name"] == spk for c in char_list):
            rc = role_counts.get(spk)
            best_role = max(rc, key=rc.get) if rc else "human"
            char_list.append({"name": spk, "gender": item.get("gender", "male"), "count": counts[spk],
                              "voice": item.get("voice", state["narrator"]), "role": best_role,
                              "traits": item.get("traits") or [], "cast_reason": item.get("cast_reason") or ""})
    char_list.sort(key=lambda x: x["count"], reverse=True)
    state["characters"] = char_list


def _job(key: str):
    jid = state.get(key)
    return jobs.get(jid) if jid else None


def _log_tail(j, n: int = 80):
    if not j or not j.get("log_path") or not os.path.exists(j["log_path"]):
        return []
    with open(j["log_path"], "r", encoding="utf-8", errors="replace") as f:
        lines = [l.rstrip() for l in f.readlines()[-n * 3:] if l.strip() and "NNPACK" not in l]
    return lines[-n:]


def _sync_jobs() -> None:
    """Приводит state к состоянию заданий в очереди (флаги, результаты, сценарий после разметки)."""
    a, s = _job("analysis_job"), _job("synth_job")
    state["is_analyzing"] = bool(a and a["status"] in ("queued", "running"))
    state["is_running"] = bool(s and s["status"] in ("queued", "running"))
    if a and a["status"] in jobs.FINISHED and state.get("loaded_analysis") != a["id"]:
        state["loaded_analysis"] = a["id"]
        if a["status"] == "done" and a["book"] == state.get("file") and a["result"].get("script"):
            _load_script_into_state(a["result"]["script"])
        elif a["status"] == "error":
            state["error"] = "Разметка не удалась: " + (a["error"] or "")
        save_state()
    if s:
        done = s["status"] == "done"
        state["result_mp3"] = s["result"].get("mp3") if done else None
        state["result_m4b"] = s["result"].get("m4b") if done else None
        state["current_stage"] = jobs.status_text(s).split("\n")[0]
        state["progress_lines"] = _log_tail(s)


@app.after_request
def _no_stale_page(resp):
    """Страница собирается из текущего состояния (идёт ли озвучка, какая книга): браузер не должен
    показывать её из кэша, иначе восстановленная после закрытия вкладка не видит идущую озвучку."""
    if resp.mimetype == "text/html":
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.after_request
def _persist(resp):
    if request.method == "POST":
        try:
            save_state()
        except Exception as e:
            print(f"[Web] Не удалось сохранить состояние: {e}", flush=True)
    return resp


def _stress_text() -> str:
    if not state.get("file"):
        return ""
    try:
        from src import stress as stress_dict
        return stress_dict.read_text(state["file"])
    except Exception:
        return ""


def _series_list() -> list:
    try:
        from src import series as series_db
        return series_db.list_series()
    except Exception:
        return []


def _universes_list() -> list:
    try:
        from src import stress as stress_dict
        return [{"name": n, "title": stress_dict.universe_title(n)} for n in stress_dict.list_universes()]
    except Exception:
        return []


_universe_cache = {}


def _book_universe() -> str:
    """Вселенная текущей книги, как её возьмёт озвучка (название для людей). Определение читает до 3 МБ текста,
    поэтому запоминается по файлу, его времени изменения, серии и выбору."""
    f = state.get("file")
    if not f:
        return ""
    try:
        from src import stress as stress_dict
        series = state.get("series") or _book_series()
        key = (f, os.path.getmtime(f), series, state.get("universe", ""))
        if key not in _universe_cache:
            _universe_cache.clear()
            name = stress_dict.resolve_universe(state.get("universe", ""), f, series)
            _universe_cache[key] = stress_dict.universe_title(name) if name else ""
        return _universe_cache[key]
    except Exception:
        return ""


def _book_series() -> str:
    try:
        from src import series as series_db
        return series_db.book_series(state["file"]) if state.get("file") else ""
    except Exception:
        return ""


def _common_stress_text() -> str:
    try:
        from src import stress as stress_dict
        return stress_dict.read_common()
    except Exception:
        return ""


@app.route('/')
def index():
    config.load_custom_voices()
    config.load_custom_jingles()
    if state.get("jingle_style") not in config.JINGLE_STYLES:
        state["jingle_style"] = config.DEFAULT_JINGLE_STYLE
    with _state_lock:
        if state.get("narrator") not in config.VOICE_CATALOG:
            state["narrator"] = _default_live_narrator() if _is_silero_locked() else config.DEFAULT_NARRATOR_VOICE
        elif _is_silero_locked() and _is_silero_voice(state["narrator"]):
            state["narrator"] = _default_live_narrator()
        state["excluded"] = {v for v in list(state["excluded"]) if v in config.VOICE_CATALOG}
    _sync_jobs()
    stress_text = _stress_text()
    common_stress_text = _common_stress_text()
    subgroup_voices = {
        sgid: [(vid, config.VOICE_CATALOG[vid]) for vid in config.voices_in_subgroup(sgid)]
        for sgid in config.VOICE_SUBGROUPS
    }
    voice_catalog_js = [
        {
            "id": sgid,
            "name": sginfo["name"],
            "short": sginfo["short"],
            "base": bool(sginfo.get("base")),
            "voices": [
                {"id": vid, "name": info["name"], "gender": info["gender"], "pitch": info["pitch"]}
                for vid, info in subgroup_voices[sgid]
            ],
        }
        for sgid, sginfo in config.VOICE_SUBGROUPS.items()
        if subgroup_voices[sgid]
    ]
    return render_template_string(
        HTML_TEMPLATE,
        file_name=state["file_name"],
        narrator=state["narrator"],
        voices=config.VOICE_CATALOG,
        voice_groups=config.VOICE_GROUPS,
        voice_subgroups=config.VOICE_SUBGROUPS,
        subgroup_voices=subgroup_voices,
        voice_catalog_js=voice_catalog_js,
        voice_roles=config.VOICE_ROLES,
        voice_roles_map=config.all_voice_roles(),
        voice_tag_groups=config.VOICE_TAG_GROUPS,
        voice_tag_groups_js=[{"id": k, "layer": v.get("layer", "archetype"), "name": v["name"], "tags": list(v["tags"])} for k, v in config.VOICE_TAG_GROUPS.items()],
        voice_meta_init_js={vid: {"tags": config.get_voice_tags(vid), "desc": info.get("desc", "")} for vid, info in config.VOICE_CATALOG.items()},
        voice_tag_hints=config.VOICE_TAG_HINTS,
        voice_tag_limits=config.VOICE_TAG_LIMITS,
        voice_axis_help=config.VOICE_AXIS_HELP,
        voice_takes_counts=_voice_takes_counts(),
        voice_arch_tags=list(config.VOICE_ARCHETYPE_TAGS),
        all_preset_tags=config.VOICE_TAGS,
        voice_tags_map=config.all_voice_tags(),
        char_preview_lines=_build_preview_lines(state.get("script") or []),
        project_name=config.PROJECT_NAME,
        project_title=config.PROJECT_TITLE,
        version=config.VERSION,
        host_ip=request.host.split(':')[0],
        is_analyzing=state.get("is_analyzing", False),
        error=state.get("error"),
        import_note=state.get("import_note"),
        stress_text=stress_text,
        stress_disputed=stress_text.count("<- проверьте"),
        common_stress_text=common_stress_text,
        series_input=state.get("series", ""),
        series_all=_series_list(),
        book_series=_book_series(),
        universe_choice=state.get("universe", ""),
        universes_all=_universes_list(),
        book_universe=_book_universe(),
        common_count=len(_parse_stress(common_stress_text)),
        excluded=state["excluded"],
        disabled_subgroups=sorted(state["disabled_subgroups"]),
        export_format=state["export_format"],
        synth=state.get("synth", "espeech"),
        live_qwen_only=_is_silero_locked(),
        moods=bool(state.get("moods")),
        mood_names=MOODS,
        jingle_style=state["jingle_style"],
        jingles=getattr(config, "JINGLE_STYLES", {}),
        speed=f"{state['speed']:g}",
        speed_text=config.speed_label(state["speed"]),
        speed_min=f"{config.SPEED_MIN:g}", speed_max=f"{config.SPEED_MAX:g}", speed_step=f"{config.SPEED_STEP:g}",
        speed_one_pct=f"{(1.0 - config.SPEED_MIN) / (config.SPEED_MAX - config.SPEED_MIN) * 100:.1f}",
        analysis_mode=state["analysis_mode"],
        is_running=state["is_running"],
        current_stage=state["current_stage"],
        progress_lines=state["progress_lines"][-40:],
        result_file=state["result_file"],
        result_mp3=state["result_mp3"],
        result_m4b=state["result_m4b"],
        script=state.get("script"),
        characters=state.get("characters", []),
    )


_LLM_STATE = {"t": 0.0, "ok": False}


def _llm_online() -> bool:
    """Отвечает ли llama-server с Qwen (кэш 15 с, чтобы шапка не дёргала сервер)."""
    now = time.time()
    if now - _LLM_STATE["t"] > 15:
        try:
            with urllib.request.urlopen(config.LLM_API_URL.rstrip("/") + "/health", timeout=0.8) as r:
                ok = r.status == 200
        except Exception:
            ok = False
        _LLM_STATE.update(t=now, ok=ok)
    return _LLM_STATE["ok"]


@app.route('/sysinfo')
def sysinfo():
    """Панель состояния сервера в шапке: память, загрузка CPU, IP, доступность Qwen."""
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0])
        used = (info["MemTotal"] - info["MemAvailable"]) / 1048576
        mem = f"{used:.1f} / {info['MemTotal'] / 1048576:.0f} GB"
    except Exception:
        mem = "?"
    try:
        cpu = f"{min(os.getloadavg()[0] / (os.cpu_count() or 1) * 100, 999):.0f}%"
    except Exception:
        cpu = "?"
    return jsonify(mem=mem, cpu=cpu, ip=request.host.split(":")[0], llm=_llm_online())


def _json_body() -> dict:
    """Тело запроса как словарь; кривой JSON или чужой Content-Type не роняет обработчик."""
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _line_index(data: dict):
    """Номер реплики сценария, если он целый и в пределах; иначе None."""
    idx = data.get("index")
    script = state.get("script") or []
    if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(script):
        return None
    return idx


@app.route('/set_format', methods=['POST'])
def set_format():
    fmt = _json_body().get("format", "both")
    if fmt in ("both", "mp3", "m4b"):
        state["export_format"] = fmt
        return jsonify(ok=True, format=fmt)
    return jsonify(ok=False, error="Неизвестный формат")


@app.route('/set_jingle', methods=['POST'])
def set_jingle():
    config.load_custom_jingles()
    j = _json_body().get("jingle", "none")
    if j in getattr(config, "JINGLE_STYLES", {}):
        state["jingle_style"] = j
        return jsonify(ok=True, jingle=j)
    return jsonify(ok=False, error="Неизвестный стиль джингла")


@app.route('/set_speed', methods=['POST'])
def set_speed():
    raw = _json_body().get("speed")
    try:
        float(raw)
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Скорость должна быть числом")
    state["speed"] = config.normalize_speed(raw)
    return jsonify(ok=True, speed=state["speed"], label=config.speed_label(state["speed"]))


@app.route('/set_series', methods=['POST'])
def set_series():
    body = _json_body()
    name = re.sub(r"\s+", " ", str(body.get("series", ""))).strip()[:100]
    save_current = bool(body.get("save_current", True))
    state["series"] = name
    saved_chars = 0
    updated = False
    saved_at = ""
    if name and save_current and state.get("file") and state.get("script"):
        from src import series as series_db
        updated = os.path.exists(series_db.path(name))
        series_db.update(name, state["file"], state["script"], force_voices=True)
        try:
            series_db.save_book_series(state["file"], name)
        except Exception:
            pass
        saved_chars = len(series_db.load(name).get("characters") or {})
        saved_at = time.strftime("%H:%M:%S")
    return jsonify(ok=True, series=name, saved_chars=saved_chars, updated=updated, saved_at=saved_at, series_all=_series_list())


@app.route('/delete_series', methods=['POST'])
def delete_series():
    from src import series as series_db
    data = _json_body()
    target = str(data.get("slug") or data.get("series") or "").strip()
    if not target:
        return jsonify(ok=False, error="Не указана серия")
    res = series_db.delete_series(target, delete_stress=bool(data.get("delete_stress", True)))
    if not res.get("ok"):
        return jsonify(ok=False, error=res.get("error", "Не удалось удалить серию"))
    deleted_slug = res["slug"]
    cleared_current = False
    if state.get("series") and series_db.slug(state["series"]) == deleted_slug:
        state["series"] = ""
        cleared_current = True
    if state.get("file") and series_db.slug(_book_series()) == deleted_slug:
        try:
            series_db.save_book_series(state["file"], "")
            cleared_current = True
        except Exception:
            pass
    return jsonify(ok=True, slug=deleted_slug, deleted=res.get("deleted", []), cleared_current=cleared_current,
                   series_all=_series_list())


@app.route('/set_universe', methods=['POST'])
def set_universe():
    from src import stress as stress_dict
    from src.casting import apply_universe_canonical_voices
    v = str(_json_body().get("universe", "")).strip()
    if v not in ("", "none") and v not in stress_dict.list_universes():
        return jsonify(ok=False, error="Нет такой вселенной")
    state["universe"] = v  # сохраняется в web_state.json после запроса (_persist)
    label = "без вселенной" if v == "none" else (stress_dict.universe_title(v) if v else "определить по книге")
    applied = {}
    if state.get("script") and v != "none":
        resolved = stress_dict.resolve_universe(v, state.get("file") or None, state.get("series") or "")
        if resolved:
            applied = apply_universe_canonical_voices(
                state["script"],
                resolved,
                characters=state.get("characters"),
                narrator_voice=state.get("narrator", ""),
                excluded_voices=list(state.get("excluded") or []),
                disabled_subgroups=list(state.get("disabled_subgroups") or []),
            )
            if applied:
                _save_script()
                if state.get("file"):
                    from src import series as series_db
                    s_name = series_db.book_series(state["file"])
                    if s_name:
                        for spk, vid in applied.items():
                            series_db.set_voice(s_name, spk, vid)
    applied_list = [f"{spk} -> {config.VOICE_CATALOG.get(vid, {}).get('name', vid)}" for spk, vid in applied.items()]
    return jsonify(ok=True, universe=v, label=label, applied=applied_list)


@app.route('/set_synth', methods=['POST'])
def set_synth():
    v = _json_body().get("synth", "espeech")
    if v in config.SYNTH_ENGINES:
        state["synth"] = v
        return jsonify(ok=True, synth=v)
    return jsonify(ok=False, error="Неизвестный синтез")


@app.route('/set_moods', methods=['POST'])
def set_moods():
    state["moods"] = bool(_json_body().get("moods"))  # сохраняется в web_state.json после запроса (_persist)
    return jsonify(ok=True, moods=state["moods"])


@app.route('/espeech_status')
def espeech_status():
    from src import espeech_link
    return jsonify(ok=espeech_link.online())


@app.route('/laptop/<action>', methods=['POST'])
def laptop(action):
    """Кнопки у статуса ноутбука: «Подключить» запускает на нём озвучку ESpeech, «Отключить» гасит её
    (src/laptop_control.py)."""
    from src import espeech_link, laptop_control
    if action == "connect":
        if espeech_link.online():
            return jsonify(ok=True, online=True, message="ноутбук уже на связи")
        ok, out = laptop_control.start()
        if not ok:
            return jsonify(ok=False, error=f"не удалось запустить озвучку на ноутбуке: {out}")
        return jsonify(ok=True, online=False, message="запускаю озвучку на ноутбуке, обычно до 2 минут")
    if action == "disconnect":
        busy = [j for j in jobs.active(kind="synth") if (j.get("params") or {}).get("synth") == "espeech"]
        if busy:
            return jsonify(ok=False, error=f"на ноутбуке идёт или ждёт очереди озвучка (задание #{busy[0]['id']}): "
                                           "дождись её или отмени")
        ok, out = laptop_control.stop()
        if not ok:
            return jsonify(ok=False, error=f"остановилось не всё: {out}")
        return jsonify(ok=True, message="озвучка на ноутбуке остановлена, видеокарта свободна")
    return jsonify(ok=False, error="неизвестное действие"), 404


@app.route('/set_analysis_mode', methods=['POST'])
def set_analysis_mode():
    m = _json_body().get("mode", "hybrid")
    if m in ("heuristic", "hybrid"):
        state["analysis_mode"] = m
        return jsonify(ok=True, mode=m)
    return jsonify(ok=False, error="Неизвестный режим анализа")


@app.route('/upload', methods=['POST'])
def upload():
    _sync_jobs()
    if 'file' not in request.files:
        return jsonify(ok=False, error="Файл не найден")
    f = request.files['file']
    if not f.filename:
        return jsonify(ok=False, error="Пустое имя файла")
    if not f.filename.lower().endswith(SUPPORTED_EXTS):
        return jsonify(ok=False, error=f"Принимаю книги в форматах {SUPPORTED_HINT}")
    if state.get("is_analyzing"):
        return jsonify(ok=False, error="Дождись окончания разметки предыдущей книги")
    if state.get("is_running"):
        return jsonify(ok=False, error="Идёт озвучка предыдущей книги: дождись её или отмени")

    # Только имя файла: «../» и служебные символы из имени убираем
    safe_name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", os.path.basename(f.filename)).lstrip(".") or "book.txt"
    # Присланный файл как есть кладём в input/_originals, в работу идёт подготовленный .fb2/.txt
    original = os.path.join(ORIGINALS_DIR, safe_name)
    f.save(original)
    try:
        imported = import_book(original, config.INPUT_DIR, config.OUTPUT_DIR, display_name=safe_name)
    except BookImportError as e:
        return jsonify(ok=False, error=f"Книгу нельзя озвучить: {e}")
    except Exception as e:
        print(f"[Web] Ошибка подготовки книги {safe_name}: {e}", flush=True)
        return jsonify(ok=False, error=f"Не удалось прочитать книгу: {e}")

    _reset_book_state()
    path = imported["path"]
    state["file"] = path
    state["file_name"] = os.path.basename(path)
    state["import_note"] = f"Загружен {imported['format']}" + (": " + "; ".join(imported["notes"]) if imported["notes"] else "")
    _start_analysis(path)
    return jsonify(ok=True, name=state["file_name"], note=state["import_note"])


ORIGINALS_DIR = os.path.join(config.INPUT_DIR, "_originals")
os.makedirs(ORIGINALS_DIR, exist_ok=True)


def _reset_book_state() -> None:
    """Забыть текущую книгу и результат прошлой озвучки (настройки голосов и формата остаются)."""
    state.update({
        "file": None, "file_name": None, "script": None, "characters": [], "error": None, "import_note": None,
        "analysis_job": None, "synth_job": None, "loaded_analysis": None,
        "is_running": False, "is_analyzing": False, "current_stage": "Ожидание", "progress_lines": [],
        "result_file": None, "result_mp3": None, "result_m4b": None,
    })


@app.route('/reset', methods=['POST'])
def reset():
    _sync_jobs()
    if state.get("is_analyzing") or state.get("is_running"):
        return jsonify(ok=False, error="Сейчас идёт разметка или озвучка: дождись её или отмени")
    _reset_book_state()
    return jsonify(ok=True)


def _start_analysis(file_path: str) -> None:
    state["script"] = None
    state["characters"] = []
    state["analysis_job"] = jobs.enqueue(
        "analyze", "web", file_path,
        {"narrator": state["narrator"], "analysis_mode": state.get("analysis_mode", "hybrid"),
         "excluded": sorted(state["excluded"]), "disabled_subgroups": sorted(state["disabled_subgroups"]),
         "series": state.get("series", ""), "synth": state.get("synth", "espeech"),
         "universe": state.get("universe", ""), "moods": bool(state.get("moods"))},
    )
    state["is_analyzing"] = True


@app.route('/analysis_status')
def analysis_status():
    _sync_jobs()
    a = _job("analysis_job")
    if not a:
        return jsonify(running=False, text="", lines=[], error=state.get("error"))
    text = "Разметка книги: " + jobs.status_text(a).replace("\n", ", ")
    return jsonify(running=a["status"] in ("queued", "running"), text=text,
                   lines=_log_tail(a, 12), error=state.get("error"))


@app.route('/reanalyze', methods=['POST'])
def reanalyze():
    _sync_jobs()
    if not state.get("file"):
        return jsonify(ok=False, error="Файл не загружен")
    if state.get("is_analyzing") or state.get("is_running"):
        return jsonify(ok=False, error="Дождись окончания текущего анализа или озвучки")
    state["error"] = None
    _start_analysis(state["file"])
    return jsonify(ok=True)


@app.route('/stress', methods=['GET', 'POST'])
def stress_route():
    """Словарь ударений текущей книги (<книга>.stress.txt)."""
    if not state.get("file"):
        return jsonify(ok=False, error="Книга не загружена")
    from src import stress as stress_dict
    if request.method == 'GET':
        return jsonify(ok=True, text=stress_dict.read_text(state["file"]))
    text = _json_body().get("text", "")
    stress_dict.write_text(state["file"], text)
    return jsonify(ok=True, **_stress_check(text))


def _parse_stress(text: str) -> dict:
    try:
        from src import stress as stress_dict
        return stress_dict.parse(text)
    except Exception:
        return {}


def _stress_check(text: str) -> dict:
    applied = _parse_stress(text)
    bad = [ln.strip() for ln in text.splitlines()
           if ln.strip() and not ln.lstrip().startswith("#") and ln.split("=")[0].strip() not in applied]
    return dict(applied=len(applied), bad=bad[:10])


@app.route('/stress_common', methods=['GET', 'POST'])
def stress_common_route():
    """Общий словарь ударений для всех книг (stress_common.txt)."""
    from src import stress as stress_dict
    if request.method == 'GET':
        return jsonify(ok=True, text=stress_dict.read_common())
    text = _json_body().get("text", "")
    if len(text) > 2_000_000:
        return jsonify(ok=False, error="Слишком большой словарь")
    stress_dict.write_common(text)
    return jsonify(ok=True, **_stress_check(text))


def _save_script() -> None:
    with _state_lock:
        path = _script_path(state["file"])
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(state["script"], f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            raise


@app.route('/update_character_voice', methods=['POST'])
def update_character_voice():
    data = _json_body()
    char_name, new_voice = data.get("character"), data.get("voice")
    if not char_name or not new_voice or new_voice not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Некорректные параметры")
    if _is_silero_locked() and _is_silero_voice(new_voice):
        return jsonify(ok=False, error="Голоса Silero заблокированы режимом «Только живые (Qwen)». Сначала выключи его.")
    if state.get("script"):
        for item in state["script"]:
            if (item.get("speaker") or "Рассказчик") == char_name:
                item["voice"] = new_voice
        for c in state.get("characters", []):
            if c["name"] == char_name:
                c["voice"] = new_voice
        _save_script()
        if state.get("file"):
            from src import series as series_db
            series_db.set_voice(series_db.book_series(state["file"]), char_name, new_voice)
    return jsonify(ok=True)


@app.route('/update_script_line', methods=['POST'])
def update_script_line():
    data = _json_body()
    idx = _line_index(data)
    if idx is None:
        return jsonify(ok=False, error="Неверный номер реплики, обнови страницу")
    if isinstance(data.get("text"), str):
        state["script"][idx]["text"] = data["text"]
    if "voice" in data and data["voice"] in config.VOICE_CATALOG:
        state["script"][idx]["voice"] = data["voice"]
    if "mood" in data:  # живое чтение: настроение, поправленное вручную; пусто = образец голоса по умолчанию
        if data["mood"] in MOODS:
            state["script"][idx]["mood"] = data["mood"]
        elif not data["mood"]:
            state["script"][idx]["mood"] = None
    _save_script()
    return jsonify(ok=True)


@app.route('/delete_script_line', methods=['POST'])
def delete_script_line():
    idx = _line_index(_json_body())
    if idx is None:
        return jsonify(ok=False, error="Неверный номер реплики, обнови страницу")
    state["script"].pop(idx)
    _save_script()
    return jsonify(ok=True)


@app.route('/download_script')
def download_script():
    if not state.get("file"):
        return "Файл не найден", 404
    script_path = _script_path(state["file"])
    if os.path.exists(script_path):
        return send_file(script_path, as_attachment=True, download_name=os.path.basename(script_path))
    return "Сценарий не найден", 404


ICON_PATH = os.path.join(config.PROJECT_ROOT, "assets", "lenin_icon.svg")


@app.route('/favicon.svg')
@app.route('/favicon.ico')
def favicon():
    # Векторная иконка проекта (профиль Ленина); /favicon.ico тоже отдаёт SVG для браузеров, что просят его по умолчанию
    if os.path.exists(ICON_PATH):
        resp = send_file(ICON_PATH, mimetype="image/svg+xml", max_age=86400)
        return resp
    return "Not found", 404


@app.route('/sample_jingle/<style>')
def sample_jingle(style):
    config.load_custom_jingles()
    if style not in config.JINGLE_STYLES:
        return "Not found", 404
    p = config.jingle_wav_path(style)
    if os.path.exists(p):
        return send_file(p, mimetype="audio/wav", max_age=0)
    return "Not found", 404


_JINGLE_EXTS = (".mp3", ".wav", ".ogg", ".m4a", ".flac", ".opus", ".aac")


@app.route('/upload_jingle', methods=['POST'])
def upload_jingle():
    import secrets as _secrets
    import subprocess as _subprocess
    import tempfile as _tempfile
    import soundfile as _sf

    config.load_custom_jingles()
    f = request.files.get("file")
    name = str(request.form.get("name") or "").strip()[:60]
    user_desc = str(request.form.get("desc") or "").strip()[:120]
    if not name:
        return jsonify(ok=False, error="Укажи название джингла")
    if not f or not f.filename:
        return jsonify(ok=False, error="Файл не выбран")
    ext = os.path.splitext(f.filename)[1].lower()
    if ext not in _JINGLE_EXTS:
        return jsonify(ok=False, error=f"Неподдерживаемый формат: {ext}")

    j_id = "cj_" + _secrets.token_hex(3)
    while j_id in config.JINGLE_STYLES:
        j_id = "cj_" + _secrets.token_hex(3)

    os.makedirs(config.CUSTOM_JINGLES_DIR, exist_ok=True)
    dest_wav = os.path.join(config.CUSTOM_JINGLES_DIR, f"jingle_{j_id}.wav")
    fd, tmp_in = _tempfile.mkstemp(prefix="lb_jingle_", suffix=ext)
    os.close(fd)
    try:
        f.save(tmp_in)
        if os.path.getsize(tmp_in) > 20 * 1024 * 1024:
            return jsonify(ok=False, error="Файл слишком большой (максимум 20 МБ)")
        r = _subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", tmp_in, "-t", "30", "-ac", "1", "-ar", "48000", dest_wav],
            capture_output=True, text=True, timeout=60,
        )
        if r.returncode != 0 or not os.path.exists(dest_wav):
            err_tail = (r.stderr or "").strip()[:200]
            print(f"[Jingle] ffmpeg error (code={r.returncode}): {err_tail}", flush=True)
            return jsonify(ok=False, error="Не удалось сконвертировать аудиофайл")
        dur = float(_sf.info(dest_wav).duration)
        if dur < 0.2:
            os.remove(dest_wav)
            return jsonify(ok=False, error="Файл слишком короткий или повреждён")
        desc = f"{user_desc} ({dur:.1f} с)" if user_desc else f"Свой джингл ({dur:.1f} с)"
        res = config.register_custom_jingle(j_id, name, desc, duration_s=dur)
        return jsonify(res)
    except Exception as e:
        if os.path.exists(dest_wav):
            try:
                os.remove(dest_wav)
            except OSError:
                pass
        return jsonify(ok=False, error=f"Ошибка загрузки: {e}")
    finally:
        if os.path.exists(tmp_in):
            try:
                os.remove(tmp_in)
            except OSError:
                pass


@app.route('/rename_jingle', methods=['POST'])
def rename_jingle():
    data = _json_body()
    j_id = str(data.get("id") or "").strip()
    new_name = str(data.get("name") or "").strip()
    new_desc = data.get("desc") if "desc" in data else None
    return jsonify(config.rename_custom_jingle(j_id, new_name, new_desc))


@app.route('/delete_jingle', methods=['POST'])
def delete_jingle():
    data = _json_body()
    j_id = str(data.get("id") or "").strip()
    res = config.delete_custom_jingle(j_id)
    reset_to_none = False
    if res.get("ok") and state.get("jingle_style") == j_id:
        state["jingle_style"] = config.DEFAULT_JINGLE_STYLE
        reset_to_none = True
    res["reset_to_none"] = reset_to_none
    return jsonify(res)


import threading as _threading

_preview_lock = _threading.Lock()
_preview_engines = {}


def _build_preview_lines(script: list, max_per_char: int = 6) -> dict:
    """Выбирает до max_per_char характерных реплик каждого персонажа для быстрой прослушки в кастинге."""
    buckets = {}
    for idx, item in enumerate(script or []):
        spk = item.get("speaker") or "Рассказчик"
        itype = item.get("type")
        if spk in ("Рассказчик", "narrator") and itype != "narrator":
            continue
        if spk not in ("Рассказчик", "narrator") and itype != "dialogue":
            continue
        txt = (item.get("text") or "").strip()
        if len(txt) < 12:
            continue
        buckets.setdefault(spk, []).append((idx, txt))
    out = {}
    for spk, items in buckets.items():
        preferred = [x for x in items if 40 <= len(x[1]) <= 220]
        pool = preferred if len(preferred) >= min(2, len(items)) else items
        if len(pool) > max_per_char:
            step = len(pool) / float(max_per_char)
            picked = [pool[int(i * step)] for i in range(max_per_char)]
        else:
            picked = pool
        out[spk] = [
            {"index": idx, "text": txt, "snippet": (txt[:95] + "...") if len(txt) > 95 else txt}
            for idx, txt in picked
        ]
    return out


def _prepare_preview_text(text: str, synth: str) -> str:
    """Готовит одну реплику так же, как основной пайплайн (словари ударений, омографы, очистка)."""
    from src import stress as stress_dict
    from src import homographs
    from src.tts_engine import clean_for_tts
    input_file = state.get("file") or ""
    series_name = state.get("series") or (_book_series() if input_file else "")
    universe = stress_dict.resolve_universe(state.get("universe", ""), input_file or None, series_name)
    t = text
    sayings = stress_dict.load_sayings(input_file or None, series_name, universe=universe)
    if sayings:
        t = stress_dict.apply_sayings(t, sayings)
    full_book_txt = " ".join(e.get("text", "") for e in (state.get("script") or [])) or t
    u_flags = stress_dict.detect_universe_book_flags(full_book_txt, universe)
    if any(u_flags.values()):
        t = stress_dict.apply_universe_contextual(t, universe, u_flags)
    if "номер-название" in stress_dict.universe_rules(universe):
        from src.text_normalizer import roman_after_names
        t = roman_after_names(t)
    forms = stress_dict.load_forms(input_file or None, series_name, universe=universe)
    if forms:
        t = stress_dict.apply(t, forms)
    t = stress_dict.mark_vse(t)
    t = homographs.mark_context(homographs.mark_compounds(t))
    return clean_for_tts(t, keep_ellipsis=(synth == "espeech"))


def _voice_takes_counts() -> dict:
    try:
        from src import voices as _v3
        return {k: len(v.get("takes") or []) for k, v in _v3.load_all_voices_v3().items()}
    except Exception:
        return {}


@app.route('/api/voices/coverage')
def api_voices_coverage():
    from src import voices as _v3
    return jsonify(_v3.coverage_matrix())


@app.route('/set_voice_meta', methods=['POST'])
def set_voice_meta():
    data = _json_body()
    vid = data.get("voice")
    if not vid or vid not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Неизвестный голос")
    try:
        saved = config.save_voice_meta(
            vid,
            tags=data.get("tags") if "tags" in data else None,
            desc=data.get("desc") if "desc" in data else None,
            name=data.get("name") if "name" in data else None,
        )
        return jsonify(ok=True, **saved)
    except Exception as e:
        return jsonify(ok=False, error=str(e))


@app.route('/set_voice_roles', methods=['POST'])
def set_voice_roles():
    data = _json_body()
    vid = data.get("voice")
    roles = data.get("roles")
    if not vid or vid not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Неизвестный голос")
    if not isinstance(roles, list):
        return jsonify(ok=False, error="Некорректный список ролей")
    saved = config.save_voice_roles(vid, roles)
    return jsonify(ok=True, voice=vid, roles=saved)


@app.route('/preview_character_voice', methods=['POST'])
def preview_character_voice():
    data = _json_body()
    char_name = str(data.get("character") or "").strip()
    voice = str(data.get("voice") or "").strip()
    line_index = data.get("line_index")
    if not voice or voice not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Некорректный голос")
    script = state.get("script") or []
    if not script:
        return jsonify(ok=False, error="Сначала загрузи и разбери книгу")
    entry = None
    if isinstance(line_index, int) and not isinstance(line_index, bool) and 0 <= line_index < len(script):
        entry = script[line_index]
    else:
        cands = _build_preview_lines(script).get(char_name) or []
        if cands:
            entry = script[cands[0]["index"]]
    if not entry or not (entry.get("text") or "").strip():
        return jsonify(ok=False, error="Реплика не найдена")
    orig_text = (entry.get("text") or "").strip()
    if len(orig_text) > 400:
        orig_text = orig_text[:400].rsplit(" ", 1)[0] + "..."
    vinfo = config.VOICE_CATALOG[voice]
    needs_espeech = bool(vinfo.get("qwen") or vinfo.get("engine") == "espeech_ref" or vinfo.get("rvc"))
    synth = "espeech" if needs_espeech else state.get("synth", "espeech")
    cleaned = _prepare_preview_text(orig_text, synth)
    if not cleaned:
        return jsonify(ok=False, error="Пустой текст после очистки")
    render_voice = voice
    if synth == "espeech" and state.get("moods") and entry.get("mood"):
        from src import moods as moods_mod
        render_voice = moods_mod.voice_for(voice, entry.get("mood"))
    if synth == "espeech":
        from src import espeech_link
        if not espeech_link.online():
            return jsonify(
                ok=False,
                error="Ноутбук Qwen/ESpeech сейчас не подключён. Нажми «Подключить» в разделе 6, чтобы услышать этот живой голос без подмены на Silero.",
            )
    from src.tts_engine import TTSEngine, ESpeechUnavailable
    last_engine = ""
    t0 = time.monotonic()
    try:
        with _preview_lock:
            eng = _preview_engines.get(synth)
            if eng is None:
                eng = TTSEngine(synth=synth)
                _preview_engines[synth] = eng
            eng.last_engine = ""
            cache_file, actual_voice, from_cache = eng.render_line(cleaned, render_voice)
            last_engine = getattr(eng, "last_engine", "") or ""
        elapsed_s = round(time.monotonic() - t0, 1)
    except ESpeechUnavailable:
        with _preview_lock:
            _preview_engines.pop("espeech", None)
        return jsonify(
            ok=False,
            error="Ноутбук Qwen/ESpeech сейчас не подключён. Нажми «Подключить» в разделе 6, чтобы услышать этот живой голос без подмены на Silero.",
        )
    except Exception as e:
        return jsonify(ok=False, error=f"Ошибка синтеза: {e}")
    fallback_note = ""
    if synth == "espeech":
        if vinfo.get("qwen") and not from_cache and last_engine and last_engine != "qwen":
            fallback_note = "Qwen временно не ответил: прозвучал запасной клон ESpeech"
            engine_label = "ESpeech (запасной)"
        elif vinfo.get("qwen"):
            engine_label = "Qwen"
        else:
            engine_label = "ESpeech"
    else:
        engine_label = "Silero"
        if actual_voice != voice:
            fb_name = config.VOICE_CATALOG.get(actual_voice, {}).get("name", actual_voice)
            fallback_note = f"Режим Silero: звучит запасной голос «{fb_name}»"
    return jsonify(
        ok=True,
        audio_url=f"/preview_audio/{os.path.basename(cache_file)}",
        voice=actual_voice,
        requested_voice=voice,
        synth=synth,
        engine_label=engine_label,
        from_cache=from_cache,
        elapsed_s=elapsed_s,
        text=orig_text,
        fallback_note=fallback_note,
    )


@app.route('/preview_audio/<filename>')
def preview_audio(filename):
    safe = os.path.basename(filename)
    if safe != filename or not re.match(r"^[0-9A-Za-z._-]+\.wav$", safe):
        return "Not found", 404
    base_dir = os.path.abspath(config.CACHE_DIR)
    full_path = os.path.abspath(os.path.join(base_dir, safe))
    if os.path.dirname(full_path) != base_dir or not os.path.exists(full_path):
        return "Not found", 404
    return send_file(full_path, mimetype="audio/wav")


_SILERO_SUBGROUPS = ("silero", "silero_cis")


def _is_silero_voice(vid: str) -> bool:
    info = config.VOICE_CATALOG.get(vid) or {}
    return info.get("subgroup") in _SILERO_SUBGROUPS or info.get("engine") in _SILERO_SUBGROUPS


def _is_silero_locked() -> bool:
    return bool(state.get("live_qwen_only")) and set(_SILERO_SUBGROUPS).issubset(state.get("disabled_subgroups") or set())


def _has_remaining_cast_pool(excluded_set: set, disabled_sg_set: set) -> bool:
    """Есть ли хотя бы один доступный голос для автокастинга (базовый или живой Qwen с ролью human/warrior)."""
    v_roles = config.all_voice_roles()
    for v, info in config.VOICE_CATALOG.items():
        if v in excluded_set or info.get("subgroup") in disabled_sg_set:
            continue
        if info.get("auto_cast", True):
            return True
        if info.get("qwen") and ("human" in v_roles.get(v, []) or "warrior" in v_roles.get(v, [])):
            return True
    return False


@app.route('/toggle_subgroup/<sgid>', methods=['POST'])
def toggle_subgroup(sgid):
    if sgid not in config.VOICE_SUBGROUPS:
        return jsonify(ok=False, error="Неизвестная категория голосов")
    if sgid in _SILERO_SUBGROUPS and _is_silero_locked():
        return jsonify(ok=False, error="Голоса Silero заблокированы режимом «Только живые (Qwen)». Нажми кнопку ещё раз, чтобы снять блокировку.")
    vids = config.voices_in_subgroup(sgid)
    auto_vids = [v for v in vids if config.VOICE_CATALOG[v].get("auto_cast", True)]
    with _state_lock:
        if sgid in state["disabled_subgroups"]:
            state["disabled_subgroups"].discard(sgid)
            state["excluded"].difference_update(auto_vids)
            enabled = True
        else:
            new_dis = state["disabled_subgroups"] | {sgid}
            new_excl = state["excluded"] | set(auto_vids)
            if not _has_remaining_cast_pool(new_excl, new_dis):
                return jsonify(ok=False, error="Нельзя отключить все голоса для автокастинга!")
            state["disabled_subgroups"].add(sgid)
            state["excluded"].update(auto_vids)
            enabled = False
        dis_snap = sorted(state["disabled_subgroups"])
        excl_snap = sorted(state["excluded"])
    return jsonify(
        ok=True,
        subgroup=sgid,
        enabled=enabled,
        disabled_subgroups=dis_snap,
        excluded=excl_snap,
    )


@app.route('/voice_preset/<preset_id>', methods=['POST'])
def voice_preset(preset_id):
    body = _json_body()
    narrator_switched = False
    with _state_lock:
        if preset_id == "live_qwen":
            if body.get("toggle") and _is_silero_locked():
                state["live_qwen_only"] = False
            else:
                if not any(info.get("qwen") for info in config.VOICE_CATALOG.values()):
                    return jsonify(ok=False, error="В каталоге нет голосов Qwen")
                for sgid in _SILERO_SUBGROUPS:
                    if sgid in config.VOICE_SUBGROUPS:
                        state["disabled_subgroups"].add(sgid)
                        auto_vids = [v for v in config.voices_in_subgroup(sgid) if config.VOICE_CATALOG[v].get("auto_cast", True)]
                        state["excluded"].update(auto_vids)
                for sgid in ("witcher", "narrators", "custom"):
                    if sgid in config.VOICE_SUBGROUPS:
                        state["disabled_subgroups"].discard(sgid)
                        state["excluded"].difference_update(config.voices_in_subgroup(sgid))
                state["synth"] = "espeech"
                state["live_qwen_only"] = True
                if _is_silero_voice(state.get("narrator", "")):
                    new_narr = _default_live_narrator()
                    if new_narr != state.get("narrator"):
                        state["narrator"] = new_narr
                        narrator_switched = True
        elif preset_id == "all_voices":
            state["live_qwen_only"] = False
            state["disabled_subgroups"].clear()
            state["excluded"].clear()
        else:
            return jsonify(ok=False, error="Неизвестный пресет голосов")
        narr_id = state.get("narrator", config.DEFAULT_NARRATOR_VOICE)
        dis_snap = sorted(state["disabled_subgroups"])
        excl_snap = sorted(state["excluded"])
        locked = _is_silero_locked()
        synth_val = state.get("synth", "espeech")
    narr_info = config.VOICE_CATALOG.get(narr_id, {})
    return jsonify(
        ok=True,
        preset=preset_id,
        synth=synth_val,
        live_qwen_only=locked,
        narrator=narr_id,
        narrator_switched=narrator_switched,
        narrator_name=narr_info.get("name", narr_id),
        narrator_gender=narr_info.get("gender", "male"),
        narrator_engine=narr_info.get("engine", ""),
        narrator_group_name=config.VOICE_GROUPS.get(narr_info.get("group", ""), {}).get("name", ""),
        disabled_subgroups=dis_snap,
        excluded=excl_snap,
    )


@app.route('/toggle/<voice_id>', methods=['POST'])
def toggle(voice_id):
    if voice_id not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Неизвестный голос")
    if _is_silero_locked() and _is_silero_voice(voice_id):
        return jsonify(ok=False, error="Голоса Silero заблокированы режимом «Только живые (Qwen)». Нажми кнопку ещё раз, чтобы снять блокировку.")
    sg = config.VOICE_CATALOG[voice_id].get("subgroup")
    with _state_lock:
        if voice_id in state["excluded"]:
            state["excluded"].discard(voice_id)
            sg_enabled = False
            if sg and sg in state["disabled_subgroups"]:
                state["disabled_subgroups"].discard(sg)
                sg_enabled = True
            return jsonify(ok=True, enabled=True, subgroup=sg, subgroup_enabled=sg_enabled)
        new_excl = state["excluded"] | {voice_id}
        if not _has_remaining_cast_pool(new_excl, state["disabled_subgroups"]):
            return jsonify(ok=False, error="Нельзя отключить все голоса для автокастинга!")
        state["excluded"].add(voice_id)
    return jsonify(ok=True, enabled=False, subgroup=sg)


@app.route('/narrator/<voice_id>', methods=['POST'])
def set_narrator(voice_id):
    if voice_id not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Неизвестный голос")
    if _is_silero_locked() and _is_silero_voice(voice_id):
        return jsonify(ok=False, error="Голоса Silero заблокированы режимом «Только живые (Qwen)». Нажми кнопку ещё раз, чтобы снять блокировку.")
    state["narrator"] = voice_id
    return jsonify(ok=True)


@app.route('/sample/<voice_id>')
def sample(voice_id):
    if voice_id not in config.VOICE_CATALOG:
        return "Not found", 404
    path = os.path.join(config.VOICE_SAMPLES_DIR, f"{voice_id}.mp3")
    if not os.path.exists(path) or os.path.getsize(path) < 1000:
        info = config.VOICE_CATALOG[voice_id]
        try:
            if info.get("ref_wav") and os.path.exists(info["ref_wav"]):
                from src import espeech_link
                if espeech_link.online():
                    from src.tts_engine import TTSEngine, save_voice_sample
                    with _preview_lock:
                        eng = _preview_engines.get("espeech")
                        if eng is None:
                            eng = TTSEngine(synth="espeech")
                            _preview_engines["espeech"] = eng
                        save_voice_sample(eng, voice_id, path)
                else:
                    import subprocess as _sp
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    tmp_mp3 = path + ".tmp.mp3"
                    _sp.run(
                        ["ffmpeg", "-y", "-loglevel", "error", "-i", info["ref_wav"],
                         "-ac", "1", "-b:a", "96k", tmp_mp3],
                        check=True, timeout=30,
                    )
                    os.replace(tmp_mp3, path)
            else:
                from src.tts_engine import TTSEngine, save_voice_sample
                with _preview_lock:
                    eng = _preview_engines.get("silero")
                    if eng is None:
                        eng = TTSEngine(synth="silero")
                        _preview_engines["silero"] = eng
                    save_voice_sample(eng, voice_id, path)
        except Exception as e:
            return f"Не удалось сделать образец голоса: {e}", 500
    return send_file(path, mimetype='audio/mpeg')


@app.route('/start', methods=['POST'])
def start():
    _sync_jobs()
    if state["is_running"]:
        return jsonify(ok=False, error="Озвучка уже идёт или стоит в очереди")
    if state.get("is_analyzing"):
        return jsonify(ok=False, error="Дождись окончания разметки книги")
    if not state["file"] or not os.path.exists(state["file"]):
        return jsonify(ok=False, error="Сначала загрузи файл книги")

    script_path = _script_path(state["file"])
    state["synth_job"] = jobs.enqueue(
        "synth", "web", state["file"],
        {"narrator": state["narrator"], "format": state.get("export_format", "both"),
         "jingle": state.get("jingle_style", "none"), "analysis_mode": state.get("analysis_mode", "hybrid"),
         "synth": state.get("synth", "espeech"),
         "speed": config.normalize_speed(state.get("speed", config.DEFAULT_SPEED)),
         "excluded": sorted(state["excluded"]), "disabled_subgroups": sorted(state["disabled_subgroups"]),
         "series": state.get("series", ""),
         "universe": state.get("universe", ""), "moods": bool(state.get("moods")),
         "script_path": script_path if (state.get("script") and os.path.exists(script_path)) else None},
    )
    state["is_running"] = True
    state["result_mp3"] = state["result_m4b"] = state["error"] = None
    state["progress_lines"] = []
    return jsonify(ok=True)


@app.route('/cancel', methods=['POST'])
def cancel():
    for key in ("synth_job", "analysis_job"):
        j = _job(key)
        if j and j["status"] in ("queued", "running") and jobs.cancel(j["id"]):
            return jsonify(ok=True)
    return jsonify(ok=False, error="Нечего отменять")


@app.route('/progress')
def progress():
    _sync_jobs()
    s = _job("synth_job")
    if not s:
        return jsonify(running=False, lines=[], stage="Ожидание", percent=0, eta="",
                       result_mp3=None, result_m4b=None, error=None)
    running = s["status"] in ("queued", "running")
    return jsonify(
        running=running,
        lines=state["progress_lines"][-80:],
        stage=jobs.status_text(s).split("\n")[0],
        percent=100 if s["status"] == "done" else s["percent"],
        eta=s["eta"] if running else "",
        result_mp3=state.get("result_mp3"),
        result_m4b=state.get("result_m4b"),
        error=s["error"] if s["status"] == "error" else None,
    )


@app.route('/files/<path:name>')
def output_file(name):
    """Готовые книги из output/ (только .mp3 и .m4b, только по имени файла)."""
    name = os.path.basename(name)
    path = os.path.join(config.OUTPUT_DIR, name)
    if not name.lower().endswith((".mp3", ".m4b")) or not os.path.isfile(path):
        return "Файл не найден", 404
    return send_file(path, as_attachment=True, download_name=name)


@app.route('/download/<fmt>')
@app.route('/download')
def download(fmt="auto"):
    _sync_jobs()
    target = None
    if fmt in ("m4b", "auto") and state.get("result_m4b") and os.path.exists(state["result_m4b"]):
        target = state["result_m4b"]
    if fmt in ("mp3", "auto") and not target and state.get("result_mp3") and os.path.exists(state["result_mp3"]):
        target = state["result_mp3"]
    if not target:
        return "Файл не найден", 404
    return send_file(target, as_attachment=True, download_name=os.path.basename(target))


jobs.init()
load_state()

def _invalidate_preview_voice(vid: str) -> None:
    with _preview_lock:
        for eng in _preview_engines.values():
            if hasattr(eng, "_ref_tags") and isinstance(eng._ref_tags, dict):
                eng._ref_tags.pop(vid, None)
            if hasattr(eng, "_ref_f0s") and isinstance(eng._ref_f0s, dict):
                eng._ref_f0s.pop(vid, None)
            if hasattr(eng, "_espeech_voices") and isinstance(eng._espeech_voices, set):
                eng._espeech_voices.discard(vid)


def _on_custom_voice_deleted(vid: str) -> None:
    _invalidate_preview_voice(vid)
    with _state_lock:
        if state.get("narrator") == vid:
            state["narrator"] = _default_live_narrator() if _is_silero_locked() else config.DEFAULT_NARRATOR_VOICE
        state["excluded"].discard(vid)
    if state.get("script"):
        changed = False
        for item in state["script"]:
            if item.get("voice") == vid:
                item["voice"] = state["narrator"]
                changed = True
        for c in state.get("characters", []):
            if c.get("voice") == vid:
                c["voice"] = state["narrator"]
                changed = True
        if changed and state.get("file"):
            try:
                _save_script()
            except Exception:
                pass
    try:
        save_state()
    except Exception:
        pass


from src.voice_studio_ui import register_studio_routes
register_studio_routes(app, on_voice_deleted=_on_custom_voice_deleted, on_voice_changed=_invalidate_preview_voice)

if __name__ == '__main__':
    from src import cleanup as _cleanup
    _cleanup.rotate_text_log(os.path.join(config.PROJECT_ROOT, "web.log"))
    port = int(os.environ.get("PORT", 5000))
    print(f"{config.PROJECT_NAME} Web UI (waitress) запущена на порту {port}", flush=True)
    try:
        from waitress import serve
        serve(app, host='0.0.0.0', port=port, threads=8)
    except ImportError:
        print("waitress не установлен, запускаю встроенный сервер Flask", flush=True)
        app.run(host='0.0.0.0', port=port, debug=False)
