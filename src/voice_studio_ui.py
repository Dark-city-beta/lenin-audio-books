"""
Веб-интерфейс Студии голосов из аудиокниг (/voice_studio).
Подключается к Flask-приложению web.py через register_studio_routes(app).
"""
import os
import re
from flask import jsonify, render_template_string, request, send_file

import config
from src import voice_studio

STUDIO_HTML = """<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Студия голосов - {{ project_title }} v{{ version }}</title>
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
        /* Фон: матрица, виньетка, CRT-строки (как на главной) */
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
        b, strong { color: #fff; font-weight: 600; }

        /* Шапка CYBER-EDITION (идентична главной) */
        .top { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; margin-bottom: 22px; }
        .brand { display: flex; align-items: center; gap: 14px; min-width: 0; }
        .logo { width: 54px; height: 54px; border-radius: 6px; flex-shrink: 0; box-shadow: 0 0 0 1px rgba(255, 75, 69, 0.6), 0 0 18px rgba(255, 75, 69, 0.45); }
        .top h1 {
            font-family: var(--mono); font-weight: 600; font-size: 28px; line-height: 1.15; letter-spacing: 0.5px;
            color: var(--red); text-shadow: 0 0 8px rgba(255, 75, 69, 0.65), 0 0 22px rgba(255, 75, 69, 0.25);
        }
        .top h1 .name { text-transform: uppercase; }
        .top h1 .edition { white-space: nowrap; }
        .subtitle {
            font-family: var(--mono); font-size: 13px; color: var(--green); margin-top: 6px; letter-spacing: 0.3px;
            text-shadow: 0 0 6px rgba(88, 245, 138, 0.45);
        }
        .top-nav { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-top: 8px; }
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

        /* Карточки со срезанными углами (как на главной) */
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
            display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
            text-shadow: 0 0 6px rgba(88, 245, 138, 0.3);
        }
        .card h2 i { font-style: normal; color: var(--green-dim); }
        .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
        .mt8 { margin-top: 8px; } .mt12 { margin-top: 12px; }
        .hint { font-size: 12px; color: var(--muted); }
        .field, select, textarea {
            background: rgba(0, 0, 0, 0.55); color: var(--text); border: 1px solid var(--line-dim);
            padding: 6px 9px; font-family: var(--mono); font-size: 12.5px;
        }
        .field:focus, select:focus, textarea:focus { outline: none; border-color: var(--green); box-shadow: 0 0 0 1px rgba(88, 245, 138, 0.3); }

        /* Кнопки в скобках [ ... ] как на главной */
        .btn {
            font-family: var(--mono); font-size: 12.5px; color: var(--text); text-decoration: none;
            padding: 5px 10px; background: rgba(0, 0, 0, 0.45); border: 1px solid var(--line-dim); cursor: pointer;
            display: inline-block; transition: border-color 0.2s, color 0.2s, background 0.2s, box-shadow 0.2s;
        }
        .btn::before { content: "[ "; color: var(--amber); }
        .btn::after { content: " ]"; color: var(--amber); }
        .btn:hover:not(:disabled) { border-color: var(--amber); color: #fff; background: rgba(255, 210, 63, 0.07); }
        .btn:disabled { opacity: 0.45; cursor: not-allowed; }
        .btn-primary {
            border-color: var(--green); color: var(--green); background: rgba(88, 245, 138, 0.10); font-weight: 600;
            box-shadow: 0 0 10px rgba(88, 245, 138, 0.16);
        }
        .btn-primary::before, .btn-primary::after { color: var(--green); }
        .btn-primary:hover:not(:disabled) {
            background: var(--green); color: var(--ink); border-color: var(--green);
            box-shadow: 0 0 16px rgba(88, 245, 138, 0.5);
        }
        .btn-primary:hover:not(:disabled)::before,
        .btn-primary:hover:not(:disabled)::after { color: var(--ink); }
        .btn-danger {
            border-color: rgba(255, 75, 69, 0.5); color: var(--red); background: rgba(255, 75, 69, 0.06);
        }
        .btn-danger::before, .btn-danger::after { color: var(--red); }
        .btn-danger:hover:not(:disabled) { border-color: var(--red); color: #fff; background: rgba(255, 75, 69, 0.20); }
        .btn-nav-cta {
            display: inline-flex; align-items: center; gap: 7px;
            font-family: var(--mono); font-size: 12.5px; font-weight: 600; letter-spacing: 0.6px;
            text-transform: uppercase; text-decoration: none; color: var(--amber);
            padding: 7px 14px;
            background: linear-gradient(90deg, rgba(255, 155, 61, 0.20) 0%, rgba(255, 210, 63, 0.12) 100%);
            border: 1px solid var(--amber);
            box-shadow: 0 0 14px rgba(255, 155, 61, 0.30), inset 0 0 12px rgba(255, 210, 63, 0.12);
            clip-path: polygon(8px 0, 100% 0, 100% calc(100% - 8px), calc(100% - 8px) 100%, 0 100%, 0 8px);
            transition: background 0.18s, color 0.18s, box-shadow 0.18s, transform 0.12s;
        }
        .btn-nav-cta:hover { background: var(--amber); color: var(--ink); box-shadow: 0 0 22px rgba(255, 210, 63, 0.65); transform: translateY(-1px); }

        .badge {
            font-family: var(--mono); font-size: 11px; padding: 2px 7px; border: 1px solid var(--line-dim);
            background: rgba(0, 0, 0, 0.45); color: var(--muted); white-space: nowrap;
        }
        .badge.ok { color: var(--green); border-color: rgba(88, 245, 138, 0.45); background: rgba(88, 245, 138, 0.08); }
        .badge.warn { color: var(--amber); border-color: rgba(255, 210, 63, 0.45); background: rgba(255, 210, 63, 0.08); }
        .badge.bad { color: var(--red); border-color: rgba(255, 75, 69, 0.45); background: rgba(255, 75, 69, 0.08); }
        .badge.cyan { color: var(--cyan); border-color: rgba(79, 216, 255, 0.45); background: rgba(79, 216, 255, 0.08); }
        .badge.added { background: rgba(255, 210, 63, 0.18); color: var(--amber); border-color: var(--amber); font-weight: 700; }

        .upload-area {
            border: 3px double var(--line); padding: 18px 16px; text-align: center;
            background: rgba(0, 0, 0, 0.34); box-shadow: inset 0 0 24px rgba(88, 245, 138, 0.06);
        }
        .browse-box {
            max-height: 250px; overflow-y: auto; border: 1px solid var(--line-dim); background: rgba(0, 0, 0, 0.48);
            padding: 6px; margin-top: 8px; scrollbar-color: var(--line-dim) rgba(0,0,0,0.4); scrollbar-width: thin;
        }
        .b-item {
            display: flex; justify-content: space-between; align-items: center; padding: 6px 9px;
            border-bottom: 1px solid var(--line-faint); cursor: pointer; font-family: var(--mono); font-size: 12.5px;
            transition: background 0.15s;
        }
        .b-item:hover { background: rgba(88, 245, 138, 0.08); color: #fff; }
        .b-item.selected { background: rgba(88, 245, 138, 0.16); border-left: 3px solid var(--green); color: #fff; }
        .progress-outer { border: 1px solid var(--line); height: 18px; padding: 2px; background: rgba(0,0,0,0.55); margin: 10px 0; }
        .progress-inner { height: 100%; width: 0%; background: var(--green); box-shadow: 0 0 10px rgba(88, 245, 138, 0.45); transition: width 0.3s; }
        .log-box {
            max-height: 180px; overflow-y: auto; background: rgba(0,0,0,0.55); border: 1px solid var(--line-dim);
            padding: 8px 10px; font-family: var(--mono); font-size: 11.5px; color: var(--green-dim);
            scrollbar-color: var(--line-dim) rgba(0,0,0,0.4); scrollbar-width: thin;
        }
        .cluster-card {
            border: 1px solid var(--line-dim); background: var(--inset); padding: 14px 16px; margin-bottom: 14px;
            box-shadow: inset 0 0 18px rgba(88, 245, 138, 0.04);
        }
        .cluster-card.has-added { border-color: rgba(255, 210, 63, 0.78); background: rgba(66, 52, 10, 0.28); }
        .cluster-card.collapsed .cluster-body { display: none; }
        .cluster-card.collapsed .cluster-head { border-bottom: none; padding-bottom: 0; margin-bottom: 0; }
        .cluster-head {
            display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
            border-bottom: 1px solid var(--line-faint); padding-bottom: 8px; margin-bottom: 10px;
        }
        .clip-card {
            border: 1px solid var(--line-faint); background: rgba(0, 0, 0, 0.38); padding: 10px 12px; margin-bottom: 8px;
        }
        .clip-card.is-added {
            border-color: rgba(255, 210, 63, 0.72); border-left: 4px solid var(--amber); background: rgba(78, 60, 12, 0.34);
        }
        .cyber-audio {
            display: flex; align-items: center; gap: 8px; padding: 5px 8px;
            border: 1px solid var(--line); background: rgba(0, 0, 0, 0.62);
            font-family: var(--mono); font-size: 11.5px; max-width: 420px; margin-top: 6px;
        }
        .cyber-audio.full { max-width: 100%; margin-top: 8px; }
        .cyber-audio-btn {
            flex: none; font-family: var(--mono); font-size: 11.5px; font-weight: 600;
            padding: 3px 10px; border: 1px solid var(--green); color: var(--green);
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
        .cyber-time { flex: none; color: var(--text); font-size: 11px; min-width: 74px; text-align: right; }
        .cyber-audio.err { border-color: var(--red); }
        .cyber-audio.err .cyber-time { color: var(--red); }
        .add-form { border-top: 1px dashed var(--line-dim); margin-top: 10px; padding-top: 10px; display: none; }
        .add-form.open { display: block; }
        .form-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 8px; }
        .form-grid label { display: flex; flex-direction: column; gap: 4px; font-size: 11.5px; color: var(--muted); font-family: var(--mono); }
        .role-chip, .tag-chip {
            font-family: var(--mono); font-size: 11px; padding: 3px 8px; border: 1px solid var(--line-dim);
            background: rgba(0,0,0,0.45); color: var(--muted); cursor: pointer; transition: border-color 0.15s, color 0.15s, background 0.15s;
        }
        .role-chip:hover, .tag-chip:hover { border-color: var(--cyan); color: #fff; }
        .role-chip.on, .tag-chip.on { border-color: var(--cyan); color: var(--cyan); background: rgba(79, 216, 255, 0.15); }
        .tag-group-row { display: flex; align-items: baseline; gap: 6px; flex-wrap: wrap; margin-top: 5px; }
        .tag-group-title { font-family: var(--mono); font-size: 10.5px; color: var(--muted); min-width: 140px; }
        .help-btn {
            display: inline-flex; align-items: center; justify-content: center; width: 16px; height: 16px;
            border-radius: 50%; border: 1px solid var(--cyan); color: var(--cyan); background: rgba(79, 216, 255, 0.08);
            font-family: var(--mono); font-size: 10px; font-weight: 700; cursor: pointer; margin-left: 5px;
            vertical-align: middle; padding: 0; line-height: 1;
        }
        .help-btn:hover, .help-btn.open { background: var(--cyan); color: #04120c; }
        .axis-help-box {
            display: none; margin: 5px 0 6px; padding: 8px 10px; font-size: 11.5px; line-height: 1.45;
            background: rgba(6, 24, 28, 0.92); border: 1px solid rgba(79, 216, 255, 0.4); color: #d3e9f2;
        }
        .axis-help-box.open { display: block; }
        .axis-help-box ul { margin: 4px 0 0 15px; padding: 0; }
        .axis-help-box li { margin-bottom: 2px; }
        .v3-extra-box { margin-top: 8px; border: 1px solid var(--line-faint); background: rgba(0, 0, 0, 0.25); padding: 6px 10px; }
        .v3-extra-box > summary { cursor: pointer; font-family: var(--mono); font-size: 11.5px; color: var(--cyan); user-select: none; }
        .take-attach-box { margin-top: 8px; padding: 8px 10px; border: 1px dashed rgba(255, 210, 63, 0.45); background: rgba(45, 36, 8, 0.22); }
        .emo3-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 8px; margin-top: 6px; }
        .emo3-card { border: 1px solid var(--line-faint); padding: 6px 8px; background: rgba(0,0,0,0.4); }
        .cov-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(195px, 1fr)); gap: 6px; margin-top: 8px; }
        .cov-cell { font-family: var(--mono); font-size: 11px; padding: 5px 8px; border: 1px solid var(--line-faint); background: rgba(0,0,0,0.35); }
        .cov-cell.gap { border-color: rgba(255, 210, 63, 0.55); color: var(--amber); }
        .tag-layer-sep { font-family: var(--mono); font-size: 10px; letter-spacing: 0.06em; text-transform: uppercase; color: var(--green); border-top: 1px solid var(--line-faint); padding-top: 6px; margin-top: 8px; opacity: 0.9; }
        .tag-chip.limit-reached { opacity: 0.35; }
        .tag-chip.is-primary { border-color: var(--amber) !important; color: var(--amber) !important; background: rgba(255, 210, 63, 0.20) !important; font-weight: 700; }
        .tag-chip.is-primary::before { content: "★ "; }
        .tag-counter { font-family: var(--mono); font-size: 10px; color: var(--muted); margin-left: 6px; text-transform: none; letter-spacing: 0; }
        .tag-counter.full { color: var(--amber); font-weight: 700; }
        .list-row {
            display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
            padding: 10px 12px; border: 1px solid var(--line-dim); background: rgba(0, 0, 0, 0.38); margin-top: 8px;
        }
        .tabs { display: flex; gap: 8px; margin-bottom: 12px; }
        .tab.on { border-color: var(--green); color: var(--green); background: rgba(88, 245, 138, 0.14); box-shadow: 0 0 10px rgba(88, 245, 138, 0.25); }
        .tab.on::before, .tab.on::after { color: var(--green); }
        .foot { position: relative; z-index: 1; max-width: 980px; margin: 6px auto 0; font-family: var(--mono); font-size: 11px; color: var(--line); text-align: center; letter-spacing: 0.5px; }

        /* Тёмные скроллбары как на главной */
        ::-webkit-scrollbar { width: 10px; height: 10px; }
        ::-webkit-scrollbar-track { background: rgba(0, 0, 0, 0.45); }
        ::-webkit-scrollbar-thumb { background: var(--line-dim); border: 2px solid rgba(0, 0, 0, 0.45); }
        ::-webkit-scrollbar-thumb:hover { background: var(--line); }

        @media (max-width: 720px) {
            .top { flex-direction: column; }
            .sys { text-align: left; white-space: normal; display: flex; flex-wrap: wrap; gap: 2px 14px; }
            .sys .granted { margin-top: 0; width: 100%; }
            .top h1 { font-size: 21px; }
            .logo { width: 44px; height: 44px; }
            .subtitle { font-size: 11px; }
            .card { padding: 18px 16px; --cut: 10px; }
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
                <p class="subtitle">VOICE STUDIO // WHISPER SEGMENTATION &amp; ECAPA CLUSTERING // QWEN CLONE<span class="cursor">_</span></p>
                <div class="top-nav">
                    <a href="/" class="btn-nav-cta">← Назад к озвучке книг</a>
                    <span class="badge warn" id="espeechBadge">ESpeech ноутбук: проверяю...</span>
                </div>
            </div>
        </div>
        <div class="sys" id="sysPanel">
            <div>ПАМЯТЬ: <b id="sysMem">...</b></div>
            <div>ЗАГРУЗКА CPU: <b id="sysCpu">...</b></div>
            <div>IP: <b id="sysIp">{{ host_ip }}</b></div>
            <div>QWEN: <b id="sysLlm">...</b></div>
            <div class="granted">«ACCESS GRANTED» <span>VOICE STUDIO: ACTIVE</span></div>
        </div>
    </header>

    <!-- 1. Источник -->
    <div class="card">
        <h2><span>1. Источник аудиокниги <i>/ Audio source</i></span></h2>
        <div class="tabs">
            <button type="button" class="btn tab on" id="tabServer" onclick="switchSrcTab('server')">Выбрать на сервере</button>
            <button type="button" class="btn tab" id="tabUpload" onclick="switchSrcTab('upload')">Загрузить файл</button>
        </div>

        <div id="srcServer">
            <div class="row">
                <button type="button" class="btn" onclick="browseServer('/mnt/city17')">/mnt/city17</button>
                <button type="button" class="btn" onclick="browseServer('/mnt/city17/voice_lab')">voice_lab</button>
                <button type="button" class="btn" onclick="browseServer('/home/dark')">/home/dark</button>
                <button type="button" class="btn" id="btnUpDir" onclick="browseParent()">↑ Вверх</button>
                <span class="hint" id="curDirPath">...</span>
            </div>
            <div class="browse-box" id="browseBox"></div>
            <div class="mt8 hint">Выбранный файл: <b id="selectedServerFile" style="color: var(--amber);">не выбран</b></div>
        </div>

        <div id="srcUpload" style="display:none;">
            <div class="upload-area">
                <input type="file" id="uploadAudioInput" accept=".mp3,.m4b,.m4a,.wav,.ogg,.flac,.opus" class="field">
                <div class="hint mt8">Файл сохранится в рабочей папке сессии на сервере Freeman.</div>
            </div>
        </div>

        <div class="row mt12">
            <label class="hint">Старт (мин): <input type="number" id="startMin" class="field" value="0" min="0" step="1" style="width:76px;"></label>
            <label class="hint">Окно анализа:
                <select id="maxMin" class="field">
                    <option value="5">5 мин (быстро)</option>
                    <option value="15" selected>15 мин (рекомендуется)</option>
                    <option value="30">30 мин</option>
                    <option value="60">60 мин</option>
                    <option value="0">Весь файл</option>
                </select>
            </label>
            <label class="hint">Кол-во голосов:
                <select id="maxClusters" class="field">
                    <option value="0" selected>Авто (все)</option>
                    <option value="10">до 10</option>
                    <option value="20">до 20</option>
                    <option value="30">до 30</option>
                    <option value="50">до 50</option>
                </select>
            </label>
            <button type="button" class="btn btn-primary" id="btnStartParse" onclick="startParse()">▶ Разобрать аудиокнигу</button>
            <span id="parseMsg" class="hint"></span>
        </div>
    </div>

    <!-- 2. Прогресс -->
    <div class="card" id="progressCard" style="display:none;">
        <h2><span>2. Разбор аудиокниги <i>/ Analysis</i></span><span class="row" style="gap:8px;align-items:center;"><span class="badge cyan" id="progStage">Ожидание</span><button type="button" class="btn btn-danger" id="btnCancelParse" style="display:none;" onclick="cancelCurrentParse()">✕ Отменить разбор</button></span></h2>
        <div class="progress-outer"><div class="progress-inner" id="progBar"></div></div>
        <div class="log-box" id="progLog"></div>
    </div>

    <!-- 3. Найденные голоса -->
    <div class="card" id="clustersCard" style="display:none;">
        <h2>
            <span>3. Найденные голоса (кластеры)</span>
            <span class="row" style="gap:10px;align-items:center;">
                <span class="hint" id="clustersMeta"></span>
                <button type="button" class="btn btn-primary" onclick="finishAndClearWorkbench()">✓ Применить и очистить стол</button>
            </span>
        </h2>
        <div id="clustersBox"></div>
    </div>

    <!-- Матрица покрытия базы голосов (v3) -->
    <div class="card">
        <details>
            <summary style="cursor:pointer;font-family:var(--mono);font-size:13px;color:var(--green);letter-spacing:0.06em;">
                📊 МАТРИЦА ПОКРЫТИЯ БАЗЫ (всего: {{ coverage.total_voices }} · Qwen: {{ coverage.total_qwen }} · пробелов &lt; 3 Qwen: {{ coverage.gaps|length }})
            </summary>
            <div class="hint mt8">Показывает, каких типов Qwen-голосов (пол × возраст × полярность) в библиотеке меньше 3. Жёлтым подсвечены незаполненные ниши для пополнения:</div>
            <div class="cov-grid">
                {% for cell in coverage.cells %}
                <div class="cov-cell {{ 'gap' if cell.qwen < 3 }}">
                    <b>{{ 'Муж' if cell.gender == 'male' else 'Жен' }} · {{ cell.age }} · {{ cell.polarity }}</b><br>
                    Qwen: {{ cell.qwen }} · всего: {{ cell.total }}
                </div>
                {% endfor %}
            </div>
        </details>
    </div>

    <!-- 4. Активный стол добавления голосов -->
    <div class="card">
        <h2>
            <span>4. Добавленные на столе (<span id="customVoicesCount">{{ workbench_voices|length }}</span>) <i>/ Workbench</i></span>
            <button type="button" class="btn btn-primary" id="btnFinishWorkbench" onclick="finishAndClearWorkbench()" title="Сохранить все голоса в комплексе, очистить рабочий стол и удалить временные нарезки аудиокниг с диска">✓ Применить и очистить стол</button>
        </h2>
        <div id="workbenchNotice" class="hint" style="display:none;margin-bottom:8px;padding:7px 10px;border:1px solid var(--green);background:rgba(88,245,138,0.10);color:var(--green);"></div>
        <div id="customVoicesBox">
            {% if workbench_voices %}
            {% for vid, info in workbench_voices.items() %}
            <div class="list-row" id="cv-{{ vid }}">
                <div>
                    <b style="color:#fff;">{{ info.name }}</b>
                    <span class="badge cyan">{{ vid }}</span>
                    <span class="badge">{{ 'Муж' if info.gender == 'male' else ('Жен' if info.gender == 'female' else 'Нейтр') }} · {{ info.f0 }} Гц</span>
                    <span class="badge">{{ voice_subgroups.get(info.subgroup, {}).get('short', info.subgroup) }}</span>
                    <span class="badge">{{ 'Qwen' if info.get('qwen') else 'ESpeech' }}</span>
                    {% set tk_n = voice_takes_map.get(vid, 1) %}
                    {% if tk_n > 1 %}<span class="badge ok">🎭 {{ tk_n }} эмоций</span>{% endif %}
                    {% set vtags = voice_tags_map.get(vid, []) %}
                    {% if vtags %}
                    <div class="row mt8" style="gap:4px;">{% for tg in vtags %}<span class="badge cyan">{{ tg }}</span>{% endfor %}</div>
                    {% endif %}
                    <div class="hint mt8">{{ info.desc }}</div>
                    <div class="cyber-audio-slot" data-preload="none" data-src="/sample/{{ vid }}"></div>
                </div>
                <button type="button" class="btn btn-danger" onclick="deleteCustomVoice('{{ vid }}')">✕ Удалить</button>
            </div>
            {% endfor %}
            {% else %}
            <div class="hint">Стол чист. Разбери новую аудиокнигу выше и нажми «Добавить в комплекс» у понравившихся голосов.</div>
            {% endif %}
        </div>
        <details id="archivedVoicesDetails" style="margin-top:12px;border-top:1px dashed var(--line-faint);padding-top:8px;{% if not archived_voices %}display:none;{% endif %}">
            <summary style="cursor:pointer;font-family:var(--mono);font-size:12px;color:var(--muted);">
                📦 Ранее добавленные в комплекс голоса (<span id="archivedVoicesCount">{{ archived_voices|length }}</span>) - свернуто, уже работают на главной
            </summary>
            <div id="archivedVoicesBox" class="mt8">
                {% for vid, info in archived_voices.items() %}
                <div class="list-row" id="cv-{{ vid }}">
                    <div>
                        <b style="color:#fff;">{{ info.name }}</b>
                        <span class="badge cyan">{{ vid }}</span>
                        <span class="badge">{{ 'Муж' if info.gender == 'male' else ('Жен' if info.gender == 'female' else 'Нейтр') }} · {{ info.f0 }} Гц</span>
                        <span class="badge">{{ voice_subgroups.get(info.subgroup, {}).get('short', info.subgroup) }}</span>
                        <span class="badge">{{ 'Qwen' if info.get('qwen') else 'ESpeech' }}</span>
                        {% set tk_n = voice_takes_map.get(vid, 1) %}
                        {% if tk_n > 1 %}<span class="badge ok">🎭 {{ tk_n }} эмоций</span>{% endif %}
                        {% set vtags = voice_tags_map.get(vid, []) %}
                        {% if vtags %}
                        <div class="row mt8" style="gap:4px;">{% for tg in vtags %}<span class="badge cyan">{{ tg }}</span>{% endfor %}</div>
                        {% endif %}
                        <div class="hint mt8">{{ info.desc }}</div>
                        <div class="cyber-audio-slot" data-preload="none" data-src="/sample/{{ vid }}"></div>
                    </div>
                    <button type="button" class="btn btn-danger" onclick="deleteCustomVoice('{{ vid }}')">✕ Удалить</button>
                </div>
                {% endfor %}
            </div>
        </details>
    </div>

    <!-- 5. Временные сессии парсинга -->
    <div class="card">
        <h2><span>5. Временные сессии парсинга (<span id="sessionsCount">{{ sessions|length }}</span>) <i>/ Sessions</i></span></h2>
        <div id="sessionsBox">
            {% if sessions %}
            {% for s in sessions %}
            <div class="list-row" id="sess-{{ s.id }}">
                <div>
                    <b style="color:#fff;">{{ s.source_name }}</b>
                    <span class="badge {{ 'ok' if s.status == 'done' else ('bad' if s.status == 'error' else 'warn') }}">{{ s.status }} {{ s.progress }}%</span>
                    <span class="badge">голосов: {{ s.clusters }}</span>
                    <span class="hint">{{ s.created }}</span>
                </div>
                <div class="row">
                    <button type="button" class="btn" onclick="openSession('{{ s.id }}')">Открыть</button>
                    <button type="button" class="btn btn-danger" onclick="deleteSession('{{ s.id }}')">✕ Удалить</button>
                </div>
            </div>
            {% endfor %}
            {% else %}
            <div class="hint">Сохранённых сессий пока нет.</div>
            {% endif %}
        </div>
    </div>
</div>

<script>
const SUBGROUPS = {{ subgroups_js|tojson }};
const ROLES = {{ roles_js|tojson }};
const TAG_GROUPS = {{ tag_groups_js|tojson }};
const TAG_HINTS = {{ tag_hints_js|tojson }};
const TAG_LIMITS = {{ tag_limits_js|tojson }};
const FALLBACK_VOICES = {{ fallbacks_js|tojson }};
const AXIS_HELP = {{ axis_help_js|tojson }};
const TAKE_MOODS = {{ take_moods_js|tojson }};
const EXISTING_VOICES = {{ existing_voices_js|tojson }};
const V3_DEFAULTS = ['нейтральный', 'реализм', 'без комедии', 'средняя масса', 'характерный'];
const AGE_ORDER = ['ребёнок', 'подросток', 'молодой', 'зрелый', 'пожилой', 'древний'];

function renderAxisHelpBtn(axisKey) {
    if (!AXIS_HELP || !AXIS_HELP[axisKey]) return '';
    return '<button type="button" class="help-toggle" title="Подсказка по категории" onclick="toggleHelpBox(this, \\'' + esc(axisKey) + '\\')">?</button>';
}

function renderAxisHelpBox(axisKey) {
    const h = AXIS_HELP && AXIS_HELP[axisKey];
    if (!h) return '';
    const arr = Array.isArray(h) ? h : (h.items || []);
    if (!arr.length) return '';
    const items = arr.map(it => '<li>' + esc(it) + '</li>').join('');
    return '<div class="axis-help-box" data-help-for="' + esc(axisKey) + '"><ul>' + items + '</ul></div>';
}

function toggleHelpBox(btn, axisKey) {
    const root = btn.closest('.add-form') || btn.closest('.clip-card') || document;
    const box = root.querySelector('.axis-help-box[data-help-for="' + axisKey + '"]');
    if (!box) return;
    const opening = !box.classList.contains('open');
    box.classList.toggle('open', opening);
    btn.classList.toggle('open', opening);
}

function updateCustomVoicesCounter() {
    const cnt = document.getElementById('customVoicesCount');
    const box = document.getElementById('customVoicesBox');
    if (cnt && box) {
        cnt.textContent = String(box.querySelectorAll('.list-row[id^="cv-"]').length);
    }
    const acnt = document.getElementById('archivedVoicesCount');
    const abox = document.getElementById('archivedVoicesBox');
    const adet = document.getElementById('archivedVoicesDetails');
    if (acnt && abox) {
        const n = abox.querySelectorAll('.list-row[id^="cv-"]').length;
        acnt.textContent = String(n);
        if (adet) adet.style.display = n > 0 ? '' : 'none';
    }
}
let curSrcMode = 'server';
let curParentDir = '';
let selectedFile = '';
let currentSessionId = '';
let pollTimer = null;

function esc(s) {
    const d = document.createElement('div');
    d.textContent = String(s == null ? '' : s);
    return d.innerHTML;
}

function switchSrcTab(mode) {
    curSrcMode = mode;
    document.getElementById('tabServer').classList.toggle('on', mode === 'server');
    document.getElementById('tabUpload').classList.toggle('on', mode === 'upload');
    document.getElementById('srcServer').style.display = mode === 'server' ? '' : 'none';
    document.getElementById('srcUpload').style.display = mode === 'upload' ? '' : 'none';
}

function browseServer(path) {
    fetch('/voice_studio/browse?path=' + encodeURIComponent(path || '/mnt/city17'))
        .then(r => r.json())
        .then(d => {
            if (!d.ok) {
                document.getElementById('browseBox').innerHTML = '<div class="hint" style="color:var(--red);">' + esc(d.error) + '</div>';
                return;
            }
            curParentDir = d.parent || '';
            document.getElementById('curDirPath').textContent = d.path;
            document.getElementById('btnUpDir').disabled = !curParentDir;
            const box = document.getElementById('browseBox');
            let html = '';
            (d.dirs || []).forEach(dir => {
                html += '<div class="b-item" data-dir="' + esc(dir.path) + '"><span>📁 ' + esc(dir.name) + '</span><span class="hint">папка</span></div>';
            });
            (d.files || []).forEach(f => {
                const cls = (f.path === selectedFile) ? 'b-item selected' : 'b-item';
                html += '<div class="' + cls + '" data-file="' + esc(f.path) + '"><span>🎵 ' + esc(f.name) + '</span><span class="hint">' + f.size_mb + ' МБ</span></div>';
            });
            if (!html) html = '<div class="hint" style="padding:8px;">Нет подпапок или аудиофайлов.</div>';
            box.innerHTML = html;
            box.querySelectorAll('[data-dir]').forEach(el => {
                el.addEventListener('click', () => browseServer(el.dataset.dir));
            });
            box.querySelectorAll('[data-file]').forEach(el => {
                el.addEventListener('click', () => {
                    selectedFile = el.dataset.file;
                    document.getElementById('selectedServerFile').textContent = selectedFile;
                    box.querySelectorAll('.b-item').forEach(x => x.classList.remove('selected'));
                    el.classList.add('selected');
                });
            });
        });
}

function browseParent() {
    if (curParentDir) browseServer(curParentDir);
}

function startParse() {
    const msg = document.getElementById('parseMsg');
    const btn = document.getElementById('btnStartParse');
    const _sMin = parseFloat(document.getElementById('startMin').value);
    const _mMin = parseFloat(document.getElementById('maxMin').value);
    const _mCl = parseInt(document.getElementById('maxClusters').value, 10);
    const startMin = isNaN(_sMin) ? 0 : _sMin;
    const maxMin = isNaN(_mMin) ? 15 : _mMin;
    const maxClusters = isNaN(_mCl) ? 0 : _mCl;

    if (curSrcMode === 'server') {
        if (!selectedFile) {
            msg.textContent = 'Сначала выбери аудиофайл выше';
            msg.style.color = 'var(--amber)';
            return;
        }
        btn.disabled = true;
        msg.textContent = 'Запускаю...';
        msg.style.color = 'var(--cyan)';
        fetch('/voice_studio/parse_server_file', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ path: selectedFile, start_min: startMin, max_min: maxMin, max_clusters: maxClusters })
        }).then(r => r.json()).then(d => {
            btn.disabled = false;
            if (!d.ok) { msg.textContent = d.error; msg.style.color = 'var(--red)'; return; }
            msg.textContent = 'Запущена сессия ' + d.session_id;
            msg.style.color = 'var(--green)';
            openSession(d.session_id);
        }).catch(e => { btn.disabled = false; msg.textContent = String(e); msg.style.color = 'var(--red)'; });
    } else {
        const inp = document.getElementById('uploadAudioInput');
        if (!inp.files || !inp.files[0]) {
            msg.textContent = 'Выбери аудиофайл для загрузки';
            msg.style.color = 'var(--amber)';
            return;
        }
        const fd = new FormData();
        fd.append('file', inp.files[0]);
        fd.append('start_min', String(startMin));
        fd.append('max_min', String(maxMin));
        fd.append('max_clusters', String(maxClusters));
        btn.disabled = true;
        msg.textContent = 'Загружаю файл...';
        msg.style.color = 'var(--cyan)';
        fetch('/voice_studio/upload_and_parse', { method: 'POST', body: fd })
            .then(r => r.json()).then(d => {
                btn.disabled = false;
                if (!d.ok) { msg.textContent = d.error; msg.style.color = 'var(--red)'; return; }
                msg.textContent = 'Загружено, сессия ' + d.session_id;
                msg.style.color = 'var(--green)';
                openSession(d.session_id);
            }).catch(e => { btn.disabled = false; msg.textContent = String(e); msg.style.color = 'var(--red)'; });
    }
}

function openSession(sid) {
    currentSessionId = sid;
    if (pollTimer) clearTimeout(pollTimer);
    document.getElementById('progressCard').style.display = '';
    pollSession();
}

function cancelCurrentParse() {
    if (!currentSessionId) return;
    const btn = document.getElementById('btnCancelParse');
    if (btn) { btn.disabled = true; btn.textContent = 'Останавливаю...'; }
    fetch('/voice_studio/cancel/' + encodeURIComponent(currentSessionId), { method: 'POST' })
        .then(r => r.json())
        .then(() => {
            if (pollTimer) clearTimeout(pollTimer);
            pollSession();
        })
        .catch(() => {
            if (btn) { btn.disabled = false; btn.textContent = '✕ Отменить разбор'; }
        });
}

function pollSession() {
    if (!currentSessionId) return;
    const sidAtCall = currentSessionId;
    fetch('/voice_studio/session/' + encodeURIComponent(sidAtCall))
        .then(r => r.json())
        .then(d => {
            if (currentSessionId !== sidAtCall) return;
            if (!d.ok) return;
            const st = d.status || {};
            const stBadge = document.getElementById('progStage');
            const cancelBtn = document.getElementById('btnCancelParse');
            const startBtn = document.getElementById('btnStartParse');
            const logEl = document.getElementById('progLog');
            const isRun = st.status === 'running';
            if (stBadge) {
                stBadge.textContent = (st.stage || '') + ' (' + (st.progress || 0) + '%)';
                stBadge.className = isRun ? 'badge cyan' : (st.status === 'done' ? 'badge ok' : (st.status === 'error' ? 'badge bad' : 'badge warn'));
            }
            if (cancelBtn) {
                cancelBtn.style.display = isRun ? '' : 'none';
                cancelBtn.disabled = false;
                cancelBtn.textContent = '✕ Отменить разбор';
            }
            if (startBtn && !isRun) startBtn.disabled = false;
            document.getElementById('progBar').style.width = (st.progress || 0) + '%';
            if (logEl) {
                logEl.innerHTML = (st.log || []).map(l => '<div>' + esc(l) + '</div>').join('');
                logEl.scrollTop = logEl.scrollHeight;
            }
            if (d.session && Array.isArray(d.session.clusters)) {
                renderClusters(d.session);
            }
            if (isRun) {
                pollTimer = setTimeout(pollSession, 2000);
            }
        })
        .catch(() => {
            if (currentSessionId === sidAtCall) {
                pollTimer = setTimeout(pollSession, 3000);
            }
        });
}

function qualityBadgeClass(label) {
    if (label === 'Чистый') return 'badge ok';
    if (label === 'Средний') return 'badge warn';
    return 'badge bad';
}

function slugifyVoiceId(name) {
    const map = {
        а:'a',б:'b',в:'v',г:'g',д:'d',е:'e',ё:'e',ж:'zh',з:'z',и:'i',й:'y',к:'k',л:'l',м:'m',
        н:'n',о:'o',п:'p',р:'r',с:'s',т:'t',у:'u',ф:'f',х:'h',ц:'ts',ч:'ch',ш:'sh',щ:'sch',
        ъ:'',ы:'y',ь:'',э:'e',ю:'yu',я:'ya'
    };
    const low = String(name || '').toLowerCase();
    let out = '';
    for (let i = 0; i < low.length; i++) {
        const ch = low[i];
        if (map[ch] !== undefined) out += map[ch];
        else if (/[a-z0-9]/.test(ch)) out += ch;
        else out += '_';
    }
    out = out.replace(/_+/g, '_').replace(/^_+|_+$/g, '').slice(0, 26);
    return out ? ('usr_' + out) : '';
}

function onVoiceNameInput(key, val) {
    const idEl = document.getElementById('vid-' + key);
    if (!idEl || idEl.dataset.manual === '1') return;
    const slug = slugifyVoiceId(val);
    if (slug) idEl.value = slug;
}

function saveClusterLabel(sid, clusterId, label, clipKeys) {
    fetch('/voice_studio/rename_cluster', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid, cluster_id: clusterId, label: label })
    }).then(r => r.json()).then(d => {
        const msg = document.getElementById('cl-msg-' + sid + '-' + clusterId);
        if (msg) {
            msg.textContent = d.ok ? 'Сохранено' : (d.error || 'Ошибка');
            msg.style.color = d.ok ? 'var(--green)' : 'var(--red)';
        }
        if (d.ok && label && Array.isArray(clipKeys)) {
            clipKeys.forEach(k => {
                const nameEl = document.getElementById('vname-' + k);
                if (nameEl) {
                    nameEl.value = label;
                    onVoiceNameInput(k, label);
                }
            });
        }
    }).catch(() => {});
}

function updateClustersMeta(sess) {
    if (!sess) return;
    const totalCl = (sess.clusters || []).length;
    let addedCl = 0;
    (sess.clusters || []).forEach(cl => {
        if (Array.isArray(cl.added_voices) && cl.added_voices.length) addedCl += 1;
    });
    const metaEl = document.getElementById('clustersMeta');
    if (metaEl) {
        metaEl.textContent = sess.source_name + ' · кластеров: ' + totalCl + ' · добавлено: ' + addedCl + ' из ' + totalCl + ' · клипов: ' + sess.total_clips;
    }
}

function toggleClusterBody(sid, clusterId) {
    const el = document.getElementById('cluster-' + sid + '-' + clusterId);
    const btn = document.getElementById('cl-fold-' + sid + '-' + clusterId);
    if (!el) return;
    const collapsed = el.classList.toggle('collapsed');
    if (btn) btn.textContent = collapsed ? '▸ Развернуть' : '▾ Свернуть';
}

let CURRENT_SESSION = null;

function renderClusters(sess) {
    CURRENT_SESSION = sess;
    const card = document.getElementById('clustersCard');
    card.style.display = '';
    updateClustersMeta(sess);
    const box = document.getElementById('clustersBox');
    let html = '';
    sess.clusters.forEach(cl => {
        const clipKeys = (cl.clips || []).map(c => sess.id + '_' + c.id);
        const clLabel = cl.custom_label || '';
        const clAdded = Array.isArray(cl.added_voices) ? cl.added_voices : [];
        const clHasAdded = clAdded.length > 0;
        const clAddedText = clAdded.map(v => v.name).join(', ');
        const clKeysJson = JSON.stringify(clipKeys).replace(/"/g, '&quot;');
        html += '<div class="cluster-card' + (clHasAdded ? ' has-added' : '') + '" id="cluster-' + esc(sess.id) + '-' + cl.id + '">';
        html += '<div class="cluster-head" style="flex-wrap:wrap;gap:8px;"><div><b style="color:#fff;font-size:15px;">' + esc(cl.label) + '</b> '
            + '<span class="badge cyan">' + (cl.gender === 'male' ? 'Мужской' : 'Женский') + ' · ~' + cl.f0_hz + ' Гц</span> '
            + '<span class="' + qualityBadgeClass(cl.quality_label) + '">' + esc(cl.quality_label) + '</span> '
            + '<span class="badge">клипов: ' + cl.count + '</span> '
            + '<span class="badge added" id="cl-added-' + esc(sess.id) + '-' + cl.id + '"' + (clHasAdded ? '' : ' style="display:none;"') + '>' + (clHasAdded ? ('✓ Добавлен: ' + esc(clAddedText)) : '') + '</span></div>'
            + '<div class="row" style="gap:6px;flex:1;min-width:260px;justify-content:flex-end;">'
            + '<input class="field" style="flex:1;max-width:280px;" id="cl-note-' + esc(sess.id) + '-' + cl.id + '" value="' + esc(clLabel) + '" placeholder="Подпись для себя: Граф Девиль, Вицин, бабка..." onchange="saveClusterLabel(\\'' + esc(sess.id) + '\\', ' + cl.id + ', this.value, ' + clKeysJson + ')">'
            + '<button type="button" class="btn" id="cl-fold-' + esc(sess.id) + '-' + cl.id + '" onclick="toggleClusterBody(\\'' + esc(sess.id) + '\\', ' + cl.id + ')">▾ Свернуть</button>'
            + '<span class="hint" id="cl-msg-' + esc(sess.id) + '-' + cl.id + '"></span></div></div>';
        html += '<div class="cluster-body">';
        cl.clips.forEach(c => {
            const key = sess.id + '_' + c.id;
            const added = c.added_voice || null;
            const defaultName = clLabel || ('Голос из ' + (sess.source_name || '').slice(0, 18));
            const sgOpts = SUBGROUPS.map(g => '<option value="' + esc(g.id) + '"' + (g.id === 'custom' ? ' selected' : '') + '>' + esc(g.name) + '</option>').join('');
            const fbOpts = FALLBACK_VOICES.filter(f => f.gender === c.gender).map(f => '<option value="' + esc(f.id) + '">' + esc(f.name) + '</option>').join('');
            const roleChips = ROLES.map(r => '<button type="button" class="role-chip' + (r.id === 'human' ? ' on' : '') + '" data-role="' + esc(r.id) + '" onclick="this.classList.toggle(\\'on\\')">' + esc(r.short) + '</button>').join('');
            const PRIMARY_LAYERS = new Set(['polarity', 'age', 'archetype']);
            const buildTagRows = (onlyPrimary) => {
                let prevL = '';
                const L_TITLES = {
                    polarity: '1 · Полярность / характер (1 клик)',
                    archetype: '2 · Архетип 4×4 (1-й = ★ Основной, до 1 запасного)',
                    age: '3 · Возраст (1-2 соседних)',
                    comedy: 'Комизм (отдельно от полярности)',
                    modes: 'Жанровый режим (дефолт: реализм)',
                    register: 'Социальный регистр речи (0-1)',
                    timbre: 'Физика тембра (0-2)',
                    mass: 'Масса голоса (дефолт: средняя масса)',
                    brightness: 'Яркость / заметность (дефолт: характерный)',
                    speech: 'Особенности речи (0-1, если есть)'
                };
                return TAG_GROUPS.filter(tg => PRIMARY_LAYERS.has(tg.layer) === onlyPrimary).map(tg => {
                    const bucket = (tg.layer === 'archetype') ? 'archetype' : tg.id;
                    const lim = TAG_LIMITS[bucket] || 99;
                    const helpKey = (tg.layer === 'archetype') ? 'archetype' : tg.id;
                    let sep = '';
                    if (tg.layer !== prevL) {
                        prevL = tg.layer;
                        const warnSpan = (tg.layer === 'archetype') ? '<span class="hint tag-limit-warn" style="color:var(--amber);margin-left:8px;text-transform:none;letter-spacing:0;"></span>' : '';
                        sep = '<div class="tag-layer-sep">' + esc(L_TITLES[tg.layer] || tg.name)
                            + ' <span class="tag-counter" data-counter="' + esc(bucket) + '">0 / ' + lim + '</span>'
                            + renderAxisHelpBtn(helpKey) + warnSpan + '</div>'
                            + renderAxisHelpBox(helpKey);
                    }
                    const rowLbl = (tg.layer === 'archetype')
                        ? '<span class="hint" style="min-width:155px;font-weight:600;color:#c9d6cf;">' + esc(tg.name) + ':</span>'
                        : '';
                    return sep + '<div class="row mt8" style="gap:4px;">' + rowLbl
                        + tg.tags.map(t => {
                            const isDef = V3_DEFAULTS.indexOf(t) !== -1;
                            return '<button type="button" class="role-chip tag-chip' + (isDef ? ' on' : '') + '" data-tag="' + esc(t) + '" data-bucket="' + esc(bucket) + '" title="' + esc(TAG_HINTS[t] || '') + '" onclick="toggleStudioTag(this)">' + esc(t) + '</button>';
                        }).join('')
                        + '</div>';
                }).join('');
            };
            const primaryTagsHtml = buildTagRows(true);
            const advTagsHtml = buildTagRows(false);
            const clipMood = c.mood_hint || 'neutral';
            const moodOpts = TAKE_MOODS.map(m => '<option value="' + esc(m.id) + '"' + (m.id === clipMood ? ' selected' : '') + '>' + esc(m.name) + '</option>').join('');
            const clAddedIds = new Set((cl.added_voices || []).map(v => v.id));
            const sortedExist = EXISTING_VOICES.slice().sort((a, b) => (clAddedIds.has(b.id) ? 1 : 0) - (clAddedIds.has(a.id) ? 1 : 0));
            const existOpts = '<option value="" selected>- не выбрано (создаю новый голос) -</option>'
                + sortedExist.map(v => '<option value="' + esc(v.id) + '">' + esc(v.name) + (clAddedIds.has(v.id) ? ' [из этого кластера]' : '') + ' (' + esc(v.id) + (v.takes > 1 ? ', ' + v.takes + ' эмоц.' : '') + ')</option>').join('');
            const isNoisy = (typeof c.noise_floor_db === 'number' && c.noise_floor_db > -30);
            const narrChecked = !isNoisy;
            const takeAdded = c.added_take || null;
            const fbGInit = (c.gender === 'male') ? 'male' : 'female';
            const defFbId = (fbGInit === 'male') ? 'eugene' : 'baya';
            const fbOptsV3 = FALLBACK_VOICES.filter(f => f.gender === fbGInit).map(f => '<option value="' + esc(f.id) + '"' + (f.id === defFbId ? ' selected' : '') + '>' + esc(f.name) + '</option>').join('');

            html += '<div class="clip-card' + ((added || takeAdded) ? ' is-added' : '') + '" id="clip-' + esc(key) + '" data-cluster-id="' + cl.id + '">';
            html += '<div class="row" style="justify-content:space-between;">'
                + '<div><span class="badge">' + esc(c.id) + '</span> '
                + '<span class="' + qualityBadgeClass(c.quality_label) + '">' + esc(c.quality_label) + '</span> '
                + '<span class="badge added" id="clip-added-' + esc(key) + '"' + (added ? '' : ' style="display:none;"') + '>' + (added ? ('✓ В комплексе: ' + esc(added.name) + ' (' + esc(added.id) + ')') : '') + '</span> '
                + (takeAdded ? ('<span class="badge ok">🎭 Дубль ' + esc(takeAdded.emotion) + ' -> ' + esc(takeAdded.voice_name) + '</span> ') : '')
                + '<span class="hint">' + c.dur + ' с · темп ' + esc(c.tempo_band || 'средний') + ' · пол ' + c.noise_floor_db + ' дБ · F0 ' + c.f0_hz + ' Гц (' + esc(pitchBand(c.gender, c.f0_hz)) + ')</span></div>'
                + '<button type="button" class="btn btn-primary" id="addbtn-' + esc(key) + '" onclick="toggleAddForm(\\'' + esc(key) + '\\')">' + (added ? '➕ Добавить ещё / дубль' : '➕ Добавить в комплекс') + '</button></div>';
            html += '<div class="cyber-audio-slot" data-full="1" data-preload="none" data-dur="' + esc(c.dur || 0) + '" data-src="' + encodeURI(c.audio_url) + '"></div>';
            html += '<div class="mt8"><div class="row" style="justify-content:space-between;align-items:center;margin-bottom:4px;"><span class="hint">Текст образца (отредактируй при ошибке Whisper):</span>'
                + '<div class="row" style="gap:6px;"><span class="hint" id="fixmsg-' + esc(key) + '"></span>'
                + '<button type="button" class="btn" style="padding:2px 8px;font-size:11px;" onclick="fixWhisperText(\\'' + esc(key) + '\\')">✨ Поправить опечатки (LLM)</button></div></div>'
                + '<textarea id="ref-' + esc(key) + '" style="width:100%;min-height:48px;">' + esc(c.text) + '</textarea></div>';
            html += '<div class="row mt8">'
                + '<input type="text" id="testtxt-' + esc(key) + '" class="field" style="flex:1;min-width:200px;" value="Проверка нового голоса. Дорога уходила в тёмный лес, и ветер шелестел в листве.">'
                + '<button type="button" class="btn" onclick="testClone(\\'' + esc(sess.id) + '\\', \\'' + esc(c.id) + '\\', \\'espeech\\')">🧪 Тест ESpeech</button>'
                + '<button type="button" class="btn" onclick="testClone(\\'' + esc(sess.id) + '\\', \\'' + esc(c.id) + '\\', \\'qwen\\')">🧪 Тест Qwen</button>'
                + '<button type="button" class="btn btn-primary" onclick="testClone3Emotions(\\'' + esc(sess.id) + '\\', \\'' + esc(c.id) + '\\')">🎭 Тест 3 эмоций (Qwen)</button>'
                + '</div><div id="clonebox-' + esc(key) + '" class="mt8"></div>';
            html += '<div class="add-form" id="addform-' + esc(key) + '">'
                + '<div class="form-grid">'
                + '<label class="hint">Название (например, Граф Девиль):<br><input class="field" style="width:100%;" id="vname-' + esc(key) + '" value="' + esc(defaultName) + '" oninput="onVoiceNameInput(\\'' + esc(key) + '\\', this.value)"></label>'
                + '<label class="hint">ID (авто из названия):<br><input class="field" style="width:100%;" id="vid-' + esc(key) + '" value="' + esc(clLabel ? slugifyVoiceId(clLabel) : ('usr_' + (sess.id || '').slice(-4) + '_' + (c.id || '').replace('cand_', ''))) + '" oninput="this.dataset.manual=\\'1\\'"></label>'
                + '<label class="hint">Пол:' + renderAxisHelpBtn('gender') + '<br><select class="field" style="width:100%;" id="vgender-' + esc(key) + '" onchange="updateFallbackOptions(\\'' + esc(key) + '\\', this.value)"><option value="male"' + (c.gender === 'male' ? ' selected' : '') + '>Мужской</option><option value="female"' + (c.gender === 'female' ? ' selected' : '') + '>Женский</option><option value="neutral">Нейтральный (ребёнок / существо / ИИ)</option></select></label>'
                + '<label class="hint">Эмоция этого клипа:<br><select class="field" style="width:100%;" id="vemo-' + esc(key) + '">' + moodOpts + '</select></label>'
                + '<label class="hint">Подгруппа:<br><select class="field" style="width:100%;" id="vsg-' + esc(key) + '">' + sgOpts + '</select></label>'
                + '<label class="hint">Движок:<br><select class="field" style="width:100%;" id="veng-' + esc(key) + '"><option value="qwen" selected>Qwen (ru-stress)</option><option value="espeech">ESpeech</option></select></label>'
                + '<label class="hint">Запасной Silero:<br><select class="field" style="width:100%;" id="vfb-' + esc(key) + '">' + fbOptsV3 + '</select></label>'
                + '</div>'
                + renderAxisHelpBox('gender')
                + '<div class="row mt8" style="align-items:center;gap:8px;">'
                + '<label style="cursor:pointer;font-size:12.5px;color:#e5f5ec;"><input type="checkbox" id="vnarr-' + esc(key) + '"' + (narrChecked ? ' checked' : '') + '> 🎙 Подходит для диктора (3-е лицо)</label>'
                + renderAxisHelpBtn('narrator_ok')
                + (isNoisy ? '<span class="badge warn">⚠ Шум ' + c.noise_floor_db + ' дБ: снято по умолчанию, можно включить</span>' : '')
                + '</div>' + renderAxisHelpBox('narrator_ok')
                + '<div class="mt8">' + primaryTagsHtml + '</div>'
                + '<details class="adv-axes"><summary>⚙ Доп. оси (уже стоят дефолты: реализм · без комедии · средняя масса · характерный) - развернуть</summary>'
                + '<div class="mt8">' + advTagsHtml + '</div>'
                + '<div class="mt8"><input class="field" style="width:100%;" id="vtags-custom-' + esc(key) + '" placeholder="Свои метки через запятую (до 3): графиня, вредная соседка, пожарный, весёлый алкаш"></div>'
                + '<div class="row mt8"><span class="hint">Допуск автокастинга:</span>' + roleChips + '</div>'
                + '</details>'
                + '<div class="row mt8"><button type="button" class="btn btn-primary" onclick="addVoiceToComplex(\\'' + esc(sess.id) + '\\', \\'' + esc(c.id) + '\\', ' + c.f0_hz + ')">✓ Сохранить как новый голос</button>'
                + '<span id="addmsg-' + esc(key) + '" class="hint"></span></div>'
                + '<details class="take-attach-box"><summary style="cursor:pointer;font-size:12px;color:var(--amber);">🎭 Доп. опция: прикрепить этот клип как 2-ю эмоцию (злость/шёпот) к уже созданному голосу</summary>'
                + '<div class="row mt8" style="gap:6px;align-items:center;">'
                + '<select class="field" style="min-width:220px;" id="take-vid-' + esc(key) + '">' + existOpts + '</select>'
                + '<button type="button" class="btn" onclick="addTakeToExisting(\\'' + esc(sess.id) + '\\', \\'' + esc(c.id) + '\\')">🎭 Добавить как дубль эмоции</button>'
                + '<span id="takemsg-' + esc(key) + '" class="hint"></span>'
                + '</div></details></div>';
            html += '</div>';
        });
        html += '</div></div>';
    });
    box.innerHTML = html;
    upgradeCyberAudios(box);
}

let _tagPickSeq = 1;
function refreshStudioTagCounters(form) {
    if (!form) return;
    Object.keys(TAG_LIMITS).forEach(bucket => {
        const lim = TAG_LIMITS[bucket];
        const allBtns = Array.from(form.querySelectorAll('.tag-chip[data-bucket="' + bucket + '"]'));
        const onCount = allBtns.filter(b => b.classList.contains('on')).length;
        const cntEl = form.querySelector('.tag-counter[data-counter="' + bucket + '"]');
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

function toggleStudioTag(btn) {
    const form = btn.closest('.add-form');
    if (!form) { btn.classList.toggle('on'); return; }
    const bucket = btn.dataset.bucket || 'archetype';
    const lim = TAG_LIMITS[bucket] || 99;
    const warn = form.querySelector('.tag-limit-warn');
    if (btn.classList.contains('on')) {
        btn.classList.remove('on');
        if (warn) warn.textContent = '';
        refreshStudioTagCounters(form);
        return;
    }
    const others = Array.from(form.querySelectorAll('.tag-chip[data-bucket="' + bucket + '"].on'));
    if (lim === 1) {
        others.forEach(b => b.classList.remove('on'));
        btn.classList.add('on');
        if (warn) warn.textContent = '';
    } else if (others.length >= lim) {
        if (warn) warn.textContent = 'Лимит: макс. ' + lim + ' - сначала снимите лишнее';
        return;
    } else {
        if (bucket === 'age' && others.length === 1) {
            const i1 = AGE_ORDER.indexOf(others[0].dataset.tag);
            const i2 = AGE_ORDER.indexOf(btn.dataset.tag);
            if (i1 >= 0 && i2 >= 0 && Math.abs(i1 - i2) > 1) {
                if (warn) warn.textContent = 'Возраст: можно выбрать только 2 соседние ступени (напр. молодой + зрелый)';
                return;
            }
        }
        btn.classList.add('on');
        btn.dataset.pickOrder = String(_tagPickSeq++);
        if (warn) warn.textContent = '';
    }
    refreshStudioTagCounters(form);
}

function fixWhisperText(key) {
    const ta = document.getElementById('ref-' + key);
    const msg = document.getElementById('fixmsg-' + key);
    if (!ta) return;
    if (msg) { msg.textContent = 'Проверяю...'; msg.style.color = 'var(--cyan)'; }
    fetch('/voice_studio/fix_text', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: ta.value })
    }).then(r => r.json()).then(d => {
        if (!d.ok) {
            if (msg) { msg.textContent = d.error || 'Не удалось исправить'; msg.style.color = 'var(--amber)'; }
            return;
        }
        ta.value = d.text;
        if (msg) { msg.textContent = 'Готово (проверь на слух)'; msg.style.color = 'var(--green)'; }
    }).catch(e => {
        if (msg) { msg.textContent = String(e); msg.style.color = 'var(--red)'; }
    });
}

function toggleAddForm(key) {
    const el = document.getElementById('addform-' + key);
    if (el) {
        const opening = !el.classList.contains('open');
        el.classList.toggle('open', opening);
        if (opening) refreshStudioTagCounters(el);
    }
}

function pitchBand(gender, f0) {
    const hz = parseInt(f0 || 0, 10);
    if (!hz) return 'средний';
    if (gender === 'female') return hz < 185 ? 'низкий' : (hz < 230 ? 'средний' : 'высокий');
    if (gender === 'child' || gender === 'neutral') return hz < 160 ? 'низкий' : (hz < 210 ? 'средний' : 'высокий');
    return hz < 110 ? 'низкий' : (hz < 150 ? 'средний' : 'высокий');
}

function updateFallbackOptions(key, gender) {
    const fb = document.getElementById('vfb-' + key);
    if (!fb) return;
    const prev = fb.value;
    const fbG = (gender === 'male') ? 'male' : 'female';
    const list = FALLBACK_VOICES.filter(f => f.gender === fbG);
    fb.innerHTML = list.map(f => '<option value="' + esc(f.id) + '">' + esc(f.name) + '</option>').join('');
    if (list.some(f => f.id === prev)) {
        fb.value = prev;
    } else if (list.length) {
        fb.value = list[0].id;
    }
}

function testClone(sid, clipId, mode) {
    const key = sid + '_' + clipId;
    const refText = document.getElementById('ref-' + key).value;
    const testText = document.getElementById('testtxt-' + key).value;
    const box = document.getElementById('clonebox-' + key);
    box.innerHTML = '<div class="hint" style="color:var(--cyan);">Синтезирую тестовый клон (' + esc(mode) + ')...</div>';
    fetch('/voice_studio/test_clone', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid, clip_id: clipId, ref_text: refText, test_text: testText, engine_mode: mode })
    }).then(r => r.json()).then(d => {
        if (!d.ok) {
            box.innerHTML = '<div class="hint" style="color:var(--amber);">' + esc(d.error) + '</div>';
            return;
        }
        const fbNote = (mode === 'qwen' && String(d.engine || '').indexOf('fallback') !== -1)
            ? '<div class="hint" style="color:var(--amber);">Qwen прогревался или был занят: прозвучал запасной ESpeech (нажми «Тест Qwen» ещё раз)</div>'
            : '';
        box.innerHTML = '<div class="hint" style="color:var(--green);">Тестовый клон (' + esc(d.engine) + '):</div>' + fbNote;
        mountCyberAudio(box, encodeURI(d.audio_url), { autoplay: true, fullWidth: true });
    }).catch(e => { box.innerHTML = '<div class="hint" style="color:var(--red);">' + esc(String(e)) + '</div>'; });
}

function testClone3Emotions(sid, clipId) {
    const key = sid + '_' + clipId;
    const refText = document.getElementById('ref-' + key).value;
    const box = document.getElementById('clonebox-' + key);
    box.innerHTML = '<div class="hint" style="color:var(--cyan);">Синтезирую 3 пробы Qwen (спокойно / злость / тихо)... ~8-12 сек</div>';
    fetch('/voice_studio/test_emotions', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid, clip_id: clipId, ref_text: refText })
    }).then(r => r.json()).then(d => {
        if (!d.ok) {
            box.innerHTML = '<div class="hint" style="color:var(--amber);">' + esc(d.error) + '</div>';
            return;
        }
        const cards = (d.samples || []).map(s =>
            '<div class="emo3-card"><div class="hint" style="color:var(--green);font-weight:600;">' + esc(s.label) + '</div>'
            + '<div class="hint" style="font-size:11px;">' + esc(s.text) + '</div>'
            + '<div class="cyber-audio-slot" data-full="1" data-src="' + encodeURI(s.audio_url) + '"></div></div>'
        ).join('');
        box.innerHTML = '<div class="emo3-grid">' + cards + '</div>';
        upgradeCyberAudios(box);
    }).catch(e => { box.innerHTML = '<div class="hint" style="color:var(--red);">' + esc(String(e)) + '</div>'; });
}

function addTakeToExisting(sid, clipId) {
    const key = sid + '_' + clipId;
    const vidEl = document.getElementById('take-vid-' + key);
    const emoEl = document.getElementById('vemo-' + key);
    const refEl = document.getElementById('ref-' + key);
    const msg = document.getElementById('takemsg-' + key);
    const voiceId = vidEl ? vidEl.value : '';
    const emotion = emoEl ? emoEl.value : 'neutral';
    const refText = refEl ? refEl.value : '';
    if (!voiceId) { if (msg) msg.textContent = 'Выбери голос'; return; }
    if (msg) { msg.textContent = 'Сохраняю дубль...'; msg.style.color = 'var(--cyan)'; }
    fetch('/voice_studio/add_take', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid, clip_id: clipId, voice_id: voiceId, emotion: emotion, ref_text: refText })
    }).then(r => r.json()).then(d => {
        if (!d.ok) {
            if (msg) { msg.textContent = d.error || 'Ошибка'; msg.style.color = 'var(--red)'; }
            return;
        }
        if (msg) {
            msg.textContent = '✓ Дубль «' + (d.emotion_ru || d.emotion) + '» добавлен к ' + d.voice_name + ' (всего дублей: ' + d.takes_count + ')';
            msg.style.color = 'var(--green)';
        }
        const clipEl = document.getElementById('clip-' + key);
        if (clipEl) clipEl.classList.add('is-added');
    }).catch(e => { if (msg) { msg.textContent = String(e); msg.style.color = 'var(--red)'; } });
}

function addVoiceToComplex(sid, clipId, f0) {
    const key = sid + '_' + clipId;
    const form = document.getElementById('addform-' + key);
    const roles = Array.from(form.querySelectorAll('.role-chip:not(.tag-chip).on')).map(b => b.dataset.role);
    const presetTags = Array.from(form.querySelectorAll('.tag-chip.on')).sort((a, b) => {
        if (a.dataset.bucket === 'archetype' && b.dataset.bucket === 'archetype') {
            return parseInt(a.dataset.pickOrder || '999999', 10) - parseInt(b.dataset.pickOrder || '999999', 10);
        }
        return 0;
    }).map(b => b.dataset.tag);
    const customTagsEl = document.getElementById('vtags-custom-' + key);
    const customTags = customTagsEl ? customTagsEl.value.split(',').map(s => s.trim()).filter(Boolean) : [];
    const tags = presetTags.concat(customTags);
    const msg = document.getElementById('addmsg-' + key);
    msg.textContent = 'Сохраняю...';
    msg.style.color = 'var(--cyan)';
    fetch('/voice_studio/add_voice', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
            session_id: sid,
            clip_id: clipId,
            id: document.getElementById('vid-' + key).value,
            name: document.getElementById('vname-' + key).value,
            gender: document.getElementById('vgender-' + key).value,
            f0: f0,
            subgroup: document.getElementById('vsg-' + key).value,
            engine_mode: document.getElementById('veng-' + key).value,
            fallback: document.getElementById('vfb-' + key).value,
            desc: '',
            ref_text: document.getElementById('ref-' + key).value,
            sample_text: document.getElementById('testtxt-' + key).value,
            roles: roles,
            tags: tags,
            emotion: (document.getElementById('vemo-' + key) || {}).value || 'neutral',
            narrator_ok: Boolean((document.getElementById('vnarr-' + key) || {}).checked)
        })
    }).then(r => r.json()).then(d => {
        if (!d.ok) { msg.textContent = d.error; msg.style.color = 'var(--red)'; return; }
        const vc = d.voice_card || { id: d.voice_id, name: document.getElementById('vname-' + key).value };
        msg.textContent = '✓ Добавлен в комплекс: ' + vc.name + ' (' + vc.id + ')';
        msg.style.color = 'var(--green)';
        const clipEl = document.getElementById('clip-' + key);
        if (clipEl) {
            clipEl.classList.add('is-added');
            const clipBadge = document.getElementById('clip-added-' + key);
            if (clipBadge) {
                clipBadge.textContent = '✓ В комплексе: ' + vc.name + ' (' + vc.id + ')';
                clipBadge.style.display = '';
            }
            const addBtn = document.getElementById('addbtn-' + key);
            if (addBtn) addBtn.textContent = '➕ Добавить ещё / обновить';
            const clId = clipEl.getAttribute('data-cluster-id');
            if (clId) {
                const clEl = document.getElementById('cluster-' + sid + '-' + clId);
                if (clEl) clEl.classList.add('has-added');
                if (CURRENT_SESSION && Array.isArray(CURRENT_SESSION.clusters)) {
                    const clObj = CURRENT_SESSION.clusters.find(x => String(x.id) === String(clId));
                    if (clObj) {
                        clObj.added_voices = Array.isArray(clObj.added_voices) ? clObj.added_voices : [];
                        if (!clObj.added_voices.some(v => v.id === vc.id)) {
                            clObj.added_voices.push({ id: vc.id, name: vc.name });
                        }
                        const clBadge = document.getElementById('cl-added-' + sid + '-' + clId);
                        if (clBadge) {
                            clBadge.textContent = '✓ Добавлен: ' + clObj.added_voices.map(v => v.name).join(', ');
                            clBadge.style.display = '';
                        }
                    }
                    updateClustersMeta(CURRENT_SESSION);
                }
            }
        }
        if (form) form.classList.remove('open');
        const cvBox = document.getElementById('customVoicesBox');
        if (cvBox && !document.getElementById('cv-' + vc.id)) {
            if (cvBox.textContent.indexOf('Стол чист') !== -1 || cvBox.textContent.indexOf('Пользовательских голосов пока нет') !== -1) cvBox.innerHTML = '';
            const tHtml = Array.isArray(vc.tags) && vc.tags.length
                ? '<div class="row mt8" style="gap:4px;">' + vc.tags.map(t => '<span class="badge cyan">' + esc(t) + '</span>').join('') + '</div>'
                : '';
            const row = document.createElement('div');
            row.className = 'list-row';
            row.id = 'cv-' + vc.id;
            row.innerHTML = '<div><b style="color:#fff;">' + esc(vc.name) + '</b> '
                + '<span class="badge cyan">' + esc(vc.id) + '</span> '
                + '<span class="badge">' + (vc.gender === 'male' ? 'Муж' : (vc.gender === 'female' ? 'Жен' : 'Нейтр')) + ' · ' + esc(vc.f0) + ' Гц</span> '
                + '<span class="badge">' + esc(vc.subgroup_short || vc.subgroup || '') + '</span> '
                + '<span class="badge">' + (vc.qwen ? 'Qwen' : 'ESpeech') + '</span>'
                + tHtml
                + '<div class="hint mt8">' + esc(vc.desc || '') + '</div>'
                + '<div class="cyber-audio-slot" data-src="/sample/' + encodeURIComponent(vc.id) + '"></div></div>'
                + '<button type="button" class="btn btn-danger" onclick="deleteCustomVoice(\\'' + esc(vc.id) + '\\')">✕ Удалить</button>';
            cvBox.prepend(row);
            upgradeCyberAudios(row);
            updateCustomVoicesCounter();
        }
        if (vc.id && !EXISTING_VOICES.some(v => v.id === vc.id)) {
            EXISTING_VOICES.unshift({ id: vc.id, name: vc.name || vc.id, gender: vc.gender || 'male', takes: 1 });
            document.querySelectorAll('select[id^="take-vid-"]').forEach(sel => {
                const opt = document.createElement('option');
                opt.value = vc.id;
                opt.textContent = (vc.name || vc.id) + ' (' + vc.id + ')';
                if (sel.options.length > 0 && sel.options[0].value === '') {
                    sel.insertBefore(opt, sel.options[1] || null);
                } else {
                    sel.prepend(opt);
                }
            });
        }
    }).catch(e => { msg.textContent = String(e); msg.style.color = 'var(--red)'; });
}

function deleteCustomVoice(vid) {
    if (!confirm('Удалить пользовательский голос «' + vid + '» из комплекса?')) return;
    fetch('/voice_studio/delete_voice', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ voice_id: vid })
    }).then(r => r.json()).then(d => {
        if (!d.ok) { alert(d.error || 'Не удалось удалить'); return; }
        const row = document.getElementById('cv-' + vid);
        if (row) row.remove();
        updateCustomVoicesCounter();
    });
}

function deleteSession(sid) {
    if (!confirm('Удалить сессию парсинга и её временные клипы?')) return;
    fetch('/voice_studio/delete_session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ session_id: sid })
    }).then(r => r.json()).then(d => {
        if (!d.ok) { alert(d.error || 'Не удалось удалить'); return; }
        const row = document.getElementById('sess-' + sid);
        if (row) row.remove();
        const sc = document.getElementById('sessionsCount');
        const sb = document.getElementById('sessionsBox');
        if (sc && sb) sc.textContent = String(sb.querySelectorAll('.list-row[id^="sess-"]').length);
    });
}

function finishAndClearWorkbench() {
    const ok = confirm(
        'Применить добавленные голоса и очистить рабочий стол?\\n\\n'
        + '- Все добавленные голоса ОСТАНУТСЯ в комплексе и доступны на главной странице.\\n'
        + '- Временные нарезки, клипы и копии разобранных аудиокниг будут удалены с диска.\\n'
        + '- Рабочий стол очистится для следующей книги.'
    );
    if (!ok) return;
    fetch('/voice_studio/finish_workbench', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: '{}'
    }).then(r => r.json()).then(d => {
        if (!d.ok) { alert(d.error || 'Не удалось очистить стол'); return; }
        if (pollTimer) { clearInterval(pollTimer); pollTimer = null; }
        currentSessionId = '';
        CURRENT_SESSION = null;
        const pc = document.getElementById('progressCard');
        const cc = document.getElementById('clustersCard');
        const cb = document.getElementById('clustersBox');
        if (pc) pc.style.display = 'none';
        if (cc) cc.style.display = 'none';
        if (cb) cb.innerHTML = '';

        const cvBox = document.getElementById('customVoicesBox');
        const abox = document.getElementById('archivedVoicesBox');
        if (cvBox && abox) {
            const rows = Array.from(cvBox.querySelectorAll('.list-row[id^="cv-"]'));
            rows.forEach(r => abox.prepend(r));
            cvBox.innerHTML = '<div class="hint">Стол чист. Разбери новую аудиокнигу выше и нажми «Добавить в комплекс» у понравившихся голосов.</div>';
        }
        updateCustomVoicesCounter();

        const sb = document.getElementById('sessionsBox');
        const sc = document.getElementById('sessionsCount');
        if (sb && !d.skipped_running) {
            sb.innerHTML = '<div class="hint">Временных сессий нет - диск очищен.</div>';
            if (sc) sc.textContent = '0';
        }
        const notice = document.getElementById('workbenchNotice');
        if (notice) {
            notice.style.display = 'block';
            notice.textContent = '✓ Стол очищен: все голоса сохранены в комплексе (' + (d.archived_voices || 0)
                + '), удалено временных сессий: ' + (d.sessions_removed || 0)
                + ' (освобождено ' + (d.freed_mb || 0) + ' МБ). Можно загружать следующую книгу.';
        }
    }).catch(e => alert('Ошибка очистки стола: ' + e));
}

function refreshEspeechBadge() {
    fetch('/espeech_status').then(r => r.json()).then(d => {
        const b = document.getElementById('espeechBadge');
        if (!b) return;
        b.className = d.ok ? 'badge ok' : 'badge warn';
        b.textContent = d.ok ? 'ESpeech ноутбук: ОНЛАЙН' : 'ESpeech ноутбук: ОФЛАЙН';
    }).catch(() => {});
}
(function initMatrix() {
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

function refreshSys() {
    fetch('/sysinfo').then(r => r.json()).then(d => {
        const m = document.getElementById('sysMem');
        const c = document.getElementById('sysCpu');
        const ip = document.getElementById('sysIp');
        const llm = document.getElementById('sysLlm');
        if (m) m.textContent = d.mem;
        if (c) c.textContent = d.cpu;
        if (ip && d.ip) ip.textContent = d.ip;
        if (llm) {
            llm.textContent = d.llm ? 'ONLINE' : 'OFFLINE';
            llm.className = d.llm ? 'ok' : 'bad';
        }
    }).catch(() => {});
}
refreshSys();
setInterval(() => { if (!document.hidden) refreshSys(); }, 10000);

function _fmtAudioTime(sec) {
    if (!isFinite(sec) || sec < 0) return '0:00';
    const s = Math.floor(sec);
    return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
}

function _pauseOtherAudios(exceptAudio) {
    document.querySelectorAll('audio').forEach(a => {
        if (a !== exceptAudio && !a.paused) {
            try { a.pause(); } catch (_) {}
        }
    });
}

function mountCyberAudio(container, srcUrl, opts) {
    const o = opts || {};
    const wrap = document.createElement('div');
    wrap.className = 'cyber-audio' + (o.fullWidth ? ' full' : '');
    const initDur = (o.duration && isFinite(o.duration) && o.duration > 0) ? Number(o.duration) : 0;
    const preload = o.preload || 'metadata';
    wrap.innerHTML =
        '<button type="button" class="cyber-audio-btn">▶ Слушать</button>'
        + '<div class="cyber-seek" title="Перемотка"><div class="cyber-seek-fill"></div></div>'
        + '<span class="cyber-time">0:00 / ' + (initDur ? _fmtAudioTime(initDur) : '--:--') + '</span>'
        + '<audio preload="' + preload + '" style="display:none;"></audio>';
    container.appendChild(wrap);

    const btn = wrap.querySelector('.cyber-audio-btn');
    const seek = wrap.querySelector('.cyber-seek');
    const fill = wrap.querySelector('.cyber-seek-fill');
    const tm = wrap.querySelector('.cyber-time');
    const a = wrap.querySelector('audio');
    let srcAttached = false;
    function ensureSrc() {
        if (!srcAttached) {
            a.src = srcUrl;
            srcAttached = true;
        }
    }
    if (preload !== 'none' || o.autoplay) {
        ensureSrc();
    }

    function syncTime() {
        const dur = (isFinite(a.duration) && a.duration > 0) ? a.duration : initDur;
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
        ensureSrc();
        if (a.paused || a.ended) {
            _pauseOtherAudios(a);
            a.play().catch(() => {});
        } else {
            a.pause();
        }
    });
    function seekToEvent(ev) {
        ensureSrc();
        const dur = (isFinite(a.duration) && a.duration > 0) ? a.duration : initDur;
        if (!dur) return;
        const rect = seek.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
        if (isFinite(a.duration) && a.duration > 0) {
            a.currentTime = ratio * a.duration;
        } else {
            a.addEventListener('loadedmetadata', function _once() {
                a.removeEventListener('loadedmetadata', _once);
                if (isFinite(a.duration) && a.duration > 0) a.currentTime = ratio * a.duration;
            });
            a.load();
        }
        fill.style.width = (ratio * 100).toFixed(1) + '%';
        tm.textContent = _fmtAudioTime(ratio * dur) + ' / ' + _fmtAudioTime(dur);
    }
    let dragging = false;
    seek.addEventListener('pointerdown', ev => {
        dragging = true;
        try { seek.setPointerCapture(ev.pointerId); } catch (_) {}
        seekToEvent(ev);
    });
    seek.addEventListener('pointermove', ev => {
        if (dragging) seekToEvent(ev);
    });
    seek.addEventListener('pointerup', () => { dragging = false; });
    seek.addEventListener('pointercancel', () => { dragging = false; });

    a.addEventListener('loadedmetadata', syncTime);
    a.addEventListener('timeupdate', syncTime);
    a.addEventListener('play', () => {
        _pauseOtherAudios(a);
        syncBtn();
    });
    a.addEventListener('pause', syncBtn);
    a.addEventListener('ended', () => { syncBtn(); syncTime(); });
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

function upgradeCyberAudios(root) {
    (root || document).querySelectorAll('.cyber-audio-slot[data-src]').forEach(slot => {
        if (slot.dataset.mounted === '1') return;
        slot.dataset.mounted = '1';
        const src = slot.dataset.src;
        const fullWidth = slot.dataset.full === '1';
        const dur = parseFloat(slot.dataset.dur || '0') || 0;
        const preload = slot.dataset.preload || 'metadata';
        mountCyberAudio(slot, src, { fullWidth, duration: dur, preload });
    });
}

refreshEspeechBadge();
browseServer('/mnt/city17');
upgradeCyberAudios(document);
const ACTIVE_SESSION_ID = {{ active_session_id|tojson }};
if (ACTIVE_SESSION_ID) {
    openSession(ACTIVE_SESSION_ID);
}
</script>
<footer class="foot">{{ project_title|upper }} v{{ version }} // VOICE STUDIO // OFFLINE NEURAL PIPELINE</footer>
</body>
</html>
"""


def register_studio_routes(app, on_voice_deleted=None, on_voice_changed=None):
    @app.route("/voice_studio")
    def voice_studio_page():
        config.load_custom_voices()
        custom = {vid: info for vid, info in config.VOICE_CATALOG.items() if info.get("custom")}
        archived_ids = voice_studio.get_archived_workbench_ids()
        workbench_voices = {vid: info for vid, info in custom.items() if vid not in archived_ids}
        archived_voices = {vid: info for vid, info in custom.items() if vid in archived_ids}
        subgroups_js = [{"id": k, "name": v["name"]} for k, v in config.VOICE_SUBGROUPS.items()]
        roles_js = [{"id": k, "short": v["short"]} for k, v in config.VOICE_ROLES.items()]
        tag_groups_js = [{"id": k, "layer": v.get("layer", "archetype"), "name": v["name"], "tags": list(v["tags"])} for k, v in config.VOICE_TAG_GROUPS.items()]
        tag_hints_js = dict(config.VOICE_TAG_HINTS)
        tag_limits_js = dict(config.VOICE_TAG_LIMITS)
        voice_tags_map = config.all_voice_tags()
        fallbacks_js = [
            {"id": vid, "name": info["name"], "gender": info["gender"]}
            for vid, info in config.VOICE_CATALOG.items()
            if info.get("group") in ("silero", "silero_cis")
        ]
        from src import voices as _v3
        v3_all = _v3.load_all_voices_v3()
        voice_takes_map = {k: len(v.get("takes") or []) for k, v in v3_all.items()}
        existing_voices_js = [
            {"id": k, "name": v.get("name", k), "gender": v.get("gender", "male"), "takes": voice_takes_map.get(k, 1)}
            for k, v in config.VOICE_CATALOG.items()
            if v.get("custom")
        ]
        take_moods_js = [{"id": m, "name": config.TAKE_MOOD_RU.get(m, m)} for m in config.TAKE_MOODS]
        cov = _v3.coverage_matrix()
        return render_template_string(
            STUDIO_HTML,
            project_title=config.PROJECT_TITLE,
            version=getattr(config, "VERSION", "0.9.0"),
            host_ip=(request.host.split(":")[0] if request.host else "192.168.31.200"),
            custom_voices=custom,
            workbench_voices=workbench_voices,
            archived_voices=archived_voices,
            voice_subgroups=config.VOICE_SUBGROUPS,
            sessions=voice_studio.list_sessions(),
            subgroups_js=subgroups_js,
            roles_js=roles_js,
            tag_groups_js=tag_groups_js,
            tag_hints_js=tag_hints_js,
            tag_limits_js=tag_limits_js,
            axis_help_js=config.VOICE_AXIS_HELP,
            take_moods_js=take_moods_js,
            existing_voices_js=existing_voices_js,
            voice_takes_map=voice_takes_map,
            coverage=cov,
            voice_tags_map=voice_tags_map,
            fallbacks_js=fallbacks_js,
            active_session_id=voice_studio.get_active_session_id() or "",
        )

    @app.route("/voice_studio/browse")
    def vs_browse():
        path = request.args.get("path", "/mnt/city17")
        return jsonify(voice_studio.browse_server_dir(path))

    def _opt_float(val, default):
        if val is None or str(val).strip() == "":
            return float(default)
        return float(val)

    def _opt_int(val, default):
        if val is None or str(val).strip() == "":
            return int(default)
        return int(val)

    @app.route("/voice_studio/parse_server_file", methods=["POST"])
    def vs_parse_server():
        data = request.get_json(silent=True) or {}
        path = str(data.get("path") or "").strip()
        if not any(os.path.abspath(path).startswith(r + os.sep) for r in voice_studio.ALLOWED_ROOTS):
            return jsonify(ok=False, error="Доступ разрешён только внутри /mnt/city17 и /home/dark")
        try:
            sid = voice_studio.start_parse_job(
                path,
                start_min=_opt_float(data.get("start_min"), 0.0),
                max_min=_opt_float(data.get("max_min"), 15.0),
                max_clusters=_opt_int(data.get("max_clusters"), 0),
            )
            return jsonify(ok=True, session_id=sid)
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/upload_and_parse", methods=["POST"])
    def vs_upload_and_parse():
        f = request.files.get("file")
        if not f or not f.filename:
            return jsonify(ok=False, error="Файл не выбран")
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in voice_studio.AUDIO_EXTS:
            return jsonify(ok=False, error=f"Неподдерживаемый формат: {ext}")
        if voice_studio.get_active_session_id():
            return jsonify(ok=False, error="Уже идёт разбор другой аудиокниги: дождись окончания или нажми «Отменить разбор»")
        sid, sdir = voice_studio.create_session_dir()
        safe = re.sub(r"[^0-9A-Za-zА-Яа-яЁё._-]", "_", os.path.basename(f.filename))[:80]
        dest = os.path.join(sdir, "source", safe)
        f.save(dest)
        try:
            voice_studio.start_parse_job(
                dest,
                start_min=_opt_float(request.form.get("start_min"), 0.0),
                max_min=_opt_float(request.form.get("max_min"), 15.0),
                max_clusters=_opt_int(request.form.get("max_clusters"), 0),
                precreated_sid=sid,
            )
            return jsonify(ok=True, session_id=sid)
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/cancel/<sid>", methods=["POST"])
    def vs_cancel(sid):
        try:
            return jsonify(voice_studio.cancel_session(sid))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/session/<sid>")
    def vs_session(sid):
        try:
            return jsonify(voice_studio.get_session(sid))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/audio/<sid>/<kind>/<filename>")
    def vs_audio(sid, kind, filename):
        if kind not in ("clips", "clones"):
            return "Not found", 404
        safe = os.path.basename(filename)
        if safe != filename or not re.match(r"^[0-9A-Za-z._-]+\.wav$", safe):
            return "Not found", 404
        try:
            sdir = voice_studio._session_dir(sid)
        except ValueError:
            return "Not found", 404
        base = os.path.abspath(os.path.join(sdir, kind))
        full = os.path.abspath(os.path.join(base, safe))
        if os.path.dirname(full) != base or not os.path.exists(full):
            return "Not found", 404
        return send_file(full, mimetype="audio/wav")

    @app.route("/voice_studio/test_clone", methods=["POST"])
    def vs_test_clone():
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(voice_studio.test_clone_clip(
                str(data.get("session_id") or ""),
                str(data.get("clip_id") or ""),
                str(data.get("ref_text") or ""),
                str(data.get("test_text") or ""),
                str(data.get("engine_mode") or "espeech"),
            ))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/add_voice", methods=["POST"])
    def vs_add_voice():
        data = request.get_json(silent=True) or {}
        try:
            res = voice_studio.add_voice_from_clip(
                str(data.get("session_id") or ""),
                str(data.get("clip_id") or ""),
                data,
            )
            if res.get("ok") and callable(on_voice_changed):
                vid = res.get("voice_id") or (res.get("voice_card") or {}).get("id") or str(data.get("id") or "").strip().lower()
                if vid:
                    on_voice_changed(vid)
            return jsonify(res)
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/rename_cluster", methods=["POST"])
    def vs_rename_cluster():
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(voice_studio.rename_cluster(
                str(data.get("session_id") or ""),
                int(data.get("cluster_id") or 0),
                str(data.get("label") or ""),
            ))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/delete_voice", methods=["POST"])
    def vs_delete_voice():
        data = request.get_json(silent=True) or {}
        vid = str(data.get("voice_id") or "").strip()
        res = config.delete_custom_voice(vid)
        if res.get("ok"):
            voice_studio._unarchive_workbench_voice(vid)
            if callable(on_voice_deleted):
                on_voice_deleted(vid)
        return jsonify(res)

    @app.route("/voice_studio/fix_text", methods=["POST"])
    def vs_fix_text():
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(voice_studio.fix_whisper_text(str(data.get("text") or "")))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/delete_session", methods=["POST"])
    def vs_delete_session():
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(voice_studio.delete_session(str(data.get("session_id") or "")))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/test_emotions", methods=["POST"])
    def vs_test_emotions():
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(voice_studio.test_clone_3_emotions(
                str(data.get("session_id") or ""),
                str(data.get("clip_id") or ""),
                str(data.get("ref_text") or ""),
            ))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/add_take", methods=["POST"])
    def vs_add_take():
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(voice_studio.add_take_to_voice(
                str(data.get("session_id") or ""),
                str(data.get("clip_id") or ""),
                str(data.get("voice_id") or ""),
                str(data.get("emotion") or "neutral"),
                str(data.get("ref_text") or ""),
            ))
        except Exception as e:
            return jsonify(ok=False, error=str(e))

    @app.route("/voice_studio/finish_workbench", methods=["POST"])
    def vs_finish_workbench():
        try:
            return jsonify(voice_studio.finish_and_clear_workbench())
        except Exception as e:
            return jsonify(ok=False, error=str(e))
