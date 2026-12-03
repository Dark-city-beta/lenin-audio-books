import os
import re
import sys
import json


import html
from flask import Flask, render_template_string, request, jsonify, send_file
import config
from src.parser_fb2 import extract_fb2_metadata
from src import jobs
from src.book_import import import_book, BookImportError, SUPPORTED_EXTS, SUPPORTED_HINT

app = Flask(__name__)
_engine = None  # TTSEngine для сэмплов, создаётся при первом запросе

# Состояние приложения
state = {
    "file": None,
    "file_name": None,
    "narrator": config.DEFAULT_NARRATOR_VOICE,
    "excluded": set(),
    "export_format": getattr(config, "DEFAULT_EXPORT_FORMAT", "both"),
    "jingle_style": getattr(config, "DEFAULT_JINGLE_STYLE", "none"),
    "speed": config.DEFAULT_SPEED,
    "analysis_mode": getattr(config, "DEFAULT_ANALYSIS_MODE", "hybrid"),
    "series": "",  # серия книг, заданная вручную ("" = определить по книге)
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
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            background: #141424;
            color: #e0e0e0;
            padding: 24px 16px;
        }
        .container {
            max-width: 960px;
            margin: 0 auto;
        }
        h1 {
            font-size: 26px;
            color: #ff6b6b;
            margin-bottom: 4px;
            display: flex;
            align-items: center;
            gap: 10px;
        }
        .subtitle {
            color: #888;
            font-size: 13px;
            margin-bottom: 20px;
        }
        .card {
            background: #1e1e38;
            border-radius: 12px;
            padding: 20px;
            margin-bottom: 16px;
            border: 1px solid #2d2d54;
        }
        .card h2 {
            font-size: 15px;
            color: #aaa;
            margin-bottom: 14px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            display: flex;
            align-items: center;
            justify-content: space-between;
        }
        .upload-area {
            border: 2px dashed #3d3d6b;
            border-radius: 8px;
            padding: 24px;
            text-align: center;
            cursor: pointer;
            transition: all 0.2s;
        }
        .upload-area:hover {
            border-color: #ff6b6b;
            background: rgba(255,107,107,0.05);
        }
        .upload-area.drag-over {
            border-color: #ff6b6b;
            background: rgba(255,107,107,0.12);
        }
        #fileInput { display: none; }
        .upload-area.has-file {
            border-color: #51cf66;
            background: rgba(81,207,102,0.05);
        }
        .file-name {
            font-size: 16px;
            color: #51cf66;
            font-weight: bold;
            margin-top: 6px;
        }
        .engine-group {
            margin-bottom: 18px;
        }
        .engine-group-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 8px 12px;
            background: #252545;
            border-radius: 8px;
            margin-bottom: 10px;
            border-left: 4px solid #4dabf7;
        }
        .engine-group-header.edge {
            border-left-color: #20c997;
            background: #182830;
        }
        .engine-group-title {
            font-weight: bold;
            font-size: 13px;
            color: #fff;
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .engine-group-desc {
            font-size: 11px;
            color: #aaa;
        }
        .voice-item {
            display: flex;
            align-items: center;
            padding: 10px 14px;
            border-radius: 8px;
            margin-bottom: 8px;
            background: #18182e;
            border: 1px solid #2d2d50;
            transition: all 0.2s;
        }
        .voice-item:hover {
            border-color: #3d3d70;
            background: #20203c;
        }
        .voice-item.disabled {
            opacity: 0.4;
            background: #131320;
            border-color: #222235;
        }
        .voice-toggle {
            width: 22px;
            height: 22px;
            border-radius: 4px;
            border: 2px solid #555;
            background: transparent;
            cursor: pointer;
            margin-right: 12px;
            position: relative;
            flex-shrink: 0;
            transition: all 0.2s;
        }
        .voice-toggle.on {
            background: #51cf66;
            border-color: #51cf66;
        }
        .voice-toggle.on::after {
            content: '✓';
            color: #1a1a2e;
            font-size: 14px;
            font-weight: bold;
            position: absolute;
            top: 50%;
            left: 50%;
            transform: translate(-50%, -50%);
        }
        .voice-info {
            flex: 1;
            display: flex;
            flex-direction: column;
            gap: 2px;
        }
        .voice-header-row {
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 6px;
        }
        .voice-name {
            font-size: 15px;
            font-weight: bold;
            color: #fff;
        }
        .badge-gender {
            font-size: 11px;
            font-weight: 600;
            padding: 2px 7px;
            border-radius: 6px;
        }
        .badge-gender.male {
            background: rgba(51, 154, 240, 0.18);
            color: #74c0fc;
            border: 1px solid rgba(51, 154, 240, 0.35);
        }
        .badge-gender.female {
            background: rgba(240, 101, 149, 0.18);
            color: #f783ac;
            border: 1px solid rgba(240, 101, 149, 0.35);
        }
        .badge-engine {
            font-size: 11px;
            font-weight: 600;
            padding: 2px 7px;
            border-radius: 6px;
        }
        .badge-engine.silero {
            background: rgba(77, 171, 247, 0.18);
            color: #4dabf7;
            border: 1px solid rgba(77, 171, 247, 0.35);
        }
        .badge-engine.edge {
            background: rgba(32, 201, 151, 0.18);
            color: #20c997;
            border: 1px solid rgba(32, 201, 151, 0.35);
        }
        .badge-engine.silero_cis {
            background: rgba(204, 93, 232, 0.18);
            color: #da77f2;
            border: 1px solid rgba(204, 93, 232, 0.35);
        }
        .engine-group-header.silero_cis {
            border-left-color: #da77f2;
        }
        summary.engine-group-header::-webkit-details-marker { display: none; }
        .voice-id-tag {
            font-size: 10px;
            color: #777;
            font-family: monospace;
            background: rgba(255, 255, 255, 0.05);
            padding: 1px 5px;
            border-radius: 4px;
        }
        .voice-desc {
            font-size: 12px;
            color: #aaa;
            margin-top: 2px;
        }
        .voice-actions {
            display: flex;
            align-items: center;
            gap: 8px;
            flex-shrink: 0;
            margin-left: 12px;
        }
        .btn-narrator {
            padding: 5px 12px;
            border-radius: 6px;
            border: 1px solid #4dabf7;
            background: transparent;
            color: #4dabf7;
            cursor: pointer;
            font-size: 12px;
            transition: all 0.2s;
        }
        .btn-narrator:hover, .btn-narrator.active {
            background: #4dabf7;
            color: #1a1a2e;
            font-weight: bold;
        }
        .btn-narrator.active {
            background: #fcc419;
            border-color: #fcc419;
            color: #1a1a2e;
        }
        .btn-play {
            padding: 5px 12px;
            border-radius: 6px;
            border: 1px solid #ff6b6b;
            background: transparent;
            color: #ff6b6b;
            cursor: pointer;
            font-size: 12px;
            transition: all 0.2s;
        }
        .btn-play:hover {
            background: #ff6b6b;
            color: white;
        }
        .btn-action-small {
            padding: 5px 10px;
            border-radius: 6px;
            border: 1px solid #555;
            background: #252545;
            color: #ccc;
            cursor: pointer;
            font-size: 12px;
            transition: all 0.2s;
        }
        .btn-action-small:hover {
            background: #3d3d6b;
            color: #fff;
        }
        .casting-table {
            width: 100%;
            border-collapse: collapse;
            margin-top: 10px;
        }
        .casting-table th, .casting-table td {
            padding: 8px 12px;
            text-align: left;
            border-bottom: 1px solid #2d2d50;
        }
        .casting-table th {
            color: #888;
            font-size: 12px;
            text-transform: uppercase;
        }
        .casting-select {
            background: #141424;
            color: #fff;
            border: 1px solid #3d3d6b;
            padding: 6px 10px;
            border-radius: 6px;
            font-size: 13px;
            width: 100%;
            max-width: 260px;
        }
        .script-table-container {
            max-height: 420px;
            overflow-y: auto;
            border: 1px solid #2d2d50;
            border-radius: 8px;
            background: #141424;
            margin-top: 10px;
        }
        .script-table {
            width: 100%;
            border-collapse: collapse;
            font-size: 13px;
        }
        .script-table th {
            position: sticky;
            top: 0;
            background: #252545;
            padding: 8px 10px;
            color: #aaa;
            text-align: left;
            border-bottom: 1px solid #3d3d6b;
        }
        .script-table td {
            padding: 6px 10px;
            border-bottom: 1px solid #1f1f35;
            vertical-align: middle;
        }
        .script-text-input {
            width: 100%;
            background: #1c1c32;
            border: 1px solid #2d2d54;
            color: #eee;
            padding: 5px 8px;
            border-radius: 4px;
            font-size: 13px;
        }
        .script-text-input:focus {
            border-color: #4dabf7;
            outline: none;
            background: #22223d;
        }
        .format-radio-label {
            display: flex;
            align-items: center;
            gap: 12px;
            padding: 10px 14px;
            border-radius: 8px;
            background: #252545;
            cursor: pointer;
            border: 1px solid #3d3d6b;
            transition: border-color 0.2s;
            margin-bottom: 8px;
        }
        .format-radio-label:hover { border-color: #ff6b6b; }
        .format-radio-label input { accent-color: #ff6b6b; width: 18px; height: 18px; }
        .speed-box { margin-top: 18px; padding: 12px 14px; border-radius: 8px; background: #252545; border: 1px solid #3d3d6b; }
        .speed-head { display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 6px; }
        .speed-value { color: #fcc419; font-weight: 600; }
        .speed-box input[type=range] { width: 100%; accent-color: #ff6b6b; margin: 12px 0 2px; }
        .speed-ticks { position: relative; height: 16px; color: #888; font-size: 11px; }
        .speed-ticks span { position: absolute; top: 0; white-space: nowrap; }
        .speed-ticks .tick-one { transform: translateX(-50%); color: #bbb; }
        .speed-actions { display: flex; gap: 8px; margin-top: 10px; flex-wrap: wrap; }
        .jingle-item {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 8px 12px;
            background: #18182e;
            border: 1px solid #2d2d50;
            border-radius: 8px;
            margin-bottom: 6px;
        }
        .btn-start {
            width: 100%;
            padding: 14px;
            border-radius: 8px;
            background: #51cf66;
            color: #1a1a2e;
            border: none;
            font-size: 17px;
            font-weight: bold;
            cursor: pointer;
            transition: all 0.2s;
        }
        .btn-start:hover:not(:disabled) {
            background: #40c057;
            transform: translateY(-1px);
        }
        .btn-start:disabled {
            background: #444;
            color: #888;
            cursor: not-allowed;
        }
        .progress-bar-outer {
            background: #252545;
            border-radius: 8px;
            height: 20px;
            overflow: hidden;
            margin: 14px 0;
        }
        .progress-bar-inner {
            background: linear-gradient(90deg, #ff6b6b, #51cf66);
            height: 100%;
            width: 0%;
            transition: width 0.4s ease;
        }
        .log-box {
            background: #10101c;
            border-radius: 8px;
            padding: 14px;
            max-height: 250px;
            overflow-y: auto;
            font-family: monospace;
            font-size: 12px;
            color: #aaa;
            line-height: 1.5;
            border: 1px solid #22223a;
        }
        .log-line { margin-bottom: 2px; }
        .log-line.highlight { color: #51cf66; font-weight: bold; }
        .log-line.error { color: #ff6b6b; }
        .btn-download {
            display: inline-block;
            padding: 10px 18px;
            border-radius: 6px;
            background: #ff6b6b;
            color: white;
            text-decoration: none;
            font-weight: bold;
            font-size: 14px;
            margin-right: 10px;
            margin-top: 8px;
            transition: opacity 0.2s;
        }
        .btn-download.m4b { background: #4dabf7; }
        .btn-download:hover { opacity: 0.9; }
        .status-badge {
            display: inline-block;
            padding: 3px 8px;
            border-radius: 4px;
            font-size: 11px;
            font-weight: bold;
            margin-left: 8px;
        }
        .status-running { background: #fcc419; color: #1a1a2e; }
        .status-idle { background: #555; color: #fff; }
    </style>
</head>
<body>
    <div class="container">
        <h1><img src="/favicon.svg" alt="" width="40" height="40" style="border-radius: 8px;"> {{ project_name }}</h1>
        <p class="subtitle">Студия многоголосой озвучки | Интерактивный кастинг и редактор сценария | CPU Mode (0% GPU)</p>

        <!-- 1. Загрузка книги -->
        <div class="card">
            <h2>1. Загрузка книги</h2>
            <div id="uploadArea" class="upload-area {{ 'has-file' if file_name }}" onclick="document.getElementById('fileInput').click()">
                <input type="file" id="fileInput" accept=".fb2,.epub,.txt,.rtf,.doc,.docx,.html,.htm,.zip" onchange="uploadFile(this)">
                {% if file_name %}
                    <div>Книга загружена и разобрана:</div>
                    <div class="file-name">📘 {{ file_name }}</div>
                    <div style="color:#888; font-size:12px; margin-top:4px">Нажми чтобы загрузить другой файл</div>
                {% else %}
                    <div style="font-size:18px; margin-bottom:8px">Нажми или перетащи файл книги</div>
                    <div style="color:#888">Поддерживаются: FB2, EPUB, TXT, RTF, DOC, DOCX, HTML и ZIP-архив с книгой (как отдаёт royallib). Кодировка определяется сама.</div>
                {% endif %}
            </div>
            <div id="analysisStatus" style="margin-top: 10px; font-size: 13px; color: #fcc419; {{ '' if is_analyzing else 'display:none;' }}">
                ⏳ Разметка книги...
            </div>
            {% if error and not is_running %}
            <div style="margin-top: 10px; font-size: 12px; color: #ff6b6b;">{{ error }}</div>
            {% endif %}
            {% if import_note and file_name %}
            <div style="margin-top: 8px; font-size: 12px; color: #888;">ℹ️ {{ import_note }}</div>
            {% endif %}
            {% if file_name and not is_running and not is_analyzing %}
            <button class="btn-action-small" style="margin-top: 10px;" onclick="resetBook()">
                🆕 Новая книга (сбросить текущую)
            </button>
            {% endif %}
            <div style="margin-top: 14px; padding: 10px 12px; background: #18182e; border: 1px solid #2d2d50; border-radius: 8px; font-size: 13px;">
                <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
                    <span style="font-weight: bold; color: #fff;">📚 Серия книг:</span>
                    <input id="seriesInput" list="seriesList" value="{{ series_input }}" placeholder="определить по книге"
                           style="flex: 1; min-width: 180px; background: #10101e; color: #e0e0e0; border: 1px solid #2d2d50; border-radius: 6px; padding: 6px 8px;">
                    <datalist id="seriesList">{% for s in series_all %}<option value="{{ s.name }}">{{ s.characters }} персонажей, книг: {{ s.books }}</option>{% endfor %}</datalist>
                    <button class="btn-action-small" onclick="setSeries()">Запомнить</button>
                    <span id="seriesSaved" style="font-size: 12px; color: #51cf66;"></span>
                </div>
                <div style="font-size: 12px; color: #888; margin-top: 6px;">
                    У книг одной серии общие персонажи и голоса: Ариман звучит одинаково во всех рассказах.
                    Пусто: серия берётся из FB2 или из названия «Серия: книга». Задай до загрузки книги
                    или нажми «Переразметить».
                    {% if book_series %}<br>Текущая книга в серии <b style="color:#4dabf7">«{{ book_series }}»</b>: смена голоса в кастинге запоминается для всей серии.{% endif %}
                </div>
            </div>
        </div>

        <!-- 2. Сценарий и Кастинг персонажей (Появляется при наличии книги) -->
        {% if script %}
        <div class="card" id="scriptCard">
            <h2>
                <span>🎭 2. Кастинг персонажей и Сценарий</span>
                <span style="font-size: 12px; font-weight: normal; color: #51cf66;">
                    {{ script|length }} фрагментов / {{ characters|length }} персонажей
                </span>
            </h2>

            <!-- Режим разметки -->
            <div style="background: #18182e; padding: 12px; border-radius: 8px; margin-bottom: 16px; border: 1px solid #2d2d50; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px;">
                <div style="display: flex; align-items: center; gap: 16px;">
                    <span style="font-size: 13px; font-weight: bold; color: #fff;">Режим анализа диалогов:</span>
                    <label style="cursor: pointer; display: flex; align-items: center; gap: 6px; font-size: 13px;">
                        <input type="radio" name="analysisMode" value="hybrid" {{ 'checked' if analysis_mode == 'hybrid' }} onchange="setAnalysisMode('hybrid')">
                        <span>🧠 Парсер + Qwen (ИИ на сервере, точнее)</span>
                    </label>
                    <label style="cursor: pointer; display: flex; align-items: center; gap: 6px; font-size: 13px;">
                        <input type="radio" name="analysisMode" value="heuristic" {{ 'checked' if analysis_mode == 'heuristic' }} onchange="setAnalysisMode('heuristic')">
                        <span>⚡ Только парсер (быстро)</span>
                    </label>
                </div>
                <button class="btn-action-small" onclick="reanalyzeBook()" id="btnReanalyze">
                    🔄 Переразметить
                </button>
            </div>

            <!-- Сводная таблица персонажей -->
            <h3 style="font-size: 14px; color: #ff6b6b; margin-bottom: 8px;">Кастинг голосов для персонажей:</h3>
            <p style="font-size: 12px; color: #888; margin-bottom: 12px;">Смена голоса в таблице мгновенно переназначает диктора для ВСЕХ реплик этого персонажа в книге.</p>
            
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
                        <td style="font-weight: bold; color: #fff;">{{ 'Рассказчик' if c.name == 'narrator' else c.name }}</td>
                        <td>
                            <span class="badge-gender {{ c.gender }}">{{ '👨 Мужской' if c.gender == 'male' else '👩 Женский' }}</span>
                        </td>
                        <td style="color: #fcc419;">{{ c.count }}</td>
                        <td>
                            <select class="casting-select" onchange="updateCharacterVoice('{{ c.name }}', this.value)">
                                {% for gid, ginfo in voice_groups.items() %}
                                <optgroup label="{{ ginfo.name }}">
                                    {% for vid, info in voices.items() if info.group == gid %}
                                    <option value="{{ vid }}" {{ 'selected' if c.voice == vid }}>
                                        {{ '👨' if info.gender == 'male' else '👩' }} {{ info.name }}, {{ info.pitch }}
                                    </option>
                                    {% endfor %}
                                </optgroup>
                                {% endfor %}
                            </select>
                        </td>
                    </tr>
                    {% endfor %}
                </tbody>
            </table>

            <!-- Словарь ударений книги -->
            <details style="margin-top: 18px; border: 1px solid #2d2d50; border-radius: 8px; padding: 10px 14px; background: #18182e;" {{ 'open' if stress_disputed }}>
                <summary style="cursor: pointer; font-weight: bold; font-size: 14px; color: #4dabf7; user-select: none;">
                    🔤 Ударения в именах и словах{{ ' (спорных: ' ~ stress_disputed ~ ')' if stress_disputed }}
                </summary>
                <p style="font-size: 12px; color: #888; margin: 8px 0;">
                    Формат: <code>слово = сл+ово</code> (знак + перед ударной гласной). Строки с # не применяются:
                    уберите #, чтобы закрепить ударение, или исправьте его. Ударение применяется ко всем падежам слова.
                    Edge ставит ударения сам и этот словарь не использует.
                </p>
                <textarea id="stressText" spellcheck="false" style="width: 100%; min-height: 220px; background: #10101e; color: #e0e0e0; border: 1px solid #2d2d50; border-radius: 6px; padding: 8px; font: 13px/1.5 ui-monospace, Consolas, monospace;">{{ stress_text }}</textarea>
                <div style="display: flex; gap: 10px; align-items: center; margin-top: 8px;">
                    <button class="btn-action-small" onclick="saveStress()">💾 Сохранить ударения</button>
                    <span id="stressSaved" style="font-size: 12px; color: #51cf66;"></span>
                </div>
            </details>

            <!-- Построчный редактор реплик -->
            <details style="margin-top: 18px; border: 1px solid #2d2d50; border-radius: 8px; padding: 10px 14px; background: #18182e;">
                <summary style="cursor: pointer; font-weight: bold; font-size: 14px; color: #4dabf7; user-select: none;">
                    📝 Построчный редактор реплик сценария (нажмите, чтобы развернуть)
                </summary>
                <p style="font-size: 12px; color: #888; margin: 8px 0;">Вы можете изменить текст реплики (например, добавить знак ударения «+»), сменить голос конкретной фразы или удалить строку.</p>
                
                <div class="script-table-container">
                    <table class="script-table">
                        <thead>
                            <tr>
                                <th style="width: 40px;">#</th>
                                <th style="width: 130px;">Говорящий</th>
                                <th style="width: 140px;">Голос</th>
                                <th>Текст реплики (редактируемый)</th>
                                <th style="width: 40px;"></th>
                            </tr>
                        </thead>
                        <tbody id="scriptTableBody">
                            {% for item in script[:150] %}
                            <tr id="row-{{ loop.index0 }}">
                                <td style="color: #777;">{{ loop.index }}</td>
                                <td style="font-weight: bold; color: {{ '#4dabf7' if item.type == 'narrator' else '#fcc419' }};">
                                    {{ item.speaker or 'Рассказчик' }}
                                </td>
                                <td>
                                    <select class="casting-select" style="font-size: 11px; padding: 3px;" onchange="updateLineVoice({{ loop.index0 }}, this.value)">
                                        {% for gid, ginfo in voice_groups.items() %}
                                        <optgroup label="{{ ginfo.name }}">
                                            {% for vid, info in voices.items() if info.group == gid %}
                                            <option value="{{ vid }}" {{ 'selected' if item.voice == vid }}>{{ info.name }}</option>
                                            {% endfor %}
                                        </optgroup>
                                        {% endfor %}
                                    </select>
                                </td>
                                <td>
                                    <input type="text" class="script-text-input" value="{{ item.text }}" onchange="updateLineText({{ loop.index0 }}, this.value)">
                                </td>
                                <td>
                                    <button style="background: transparent; border: none; color: #ff6b6b; cursor: pointer; font-size: 14px;" onclick="deleteLine({{ loop.index0 }})" title="Удалить реплику">✕</button>
                                </td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
                {% if script|length > 150 %}
                <div style="color: #888; font-size: 12px; margin-top: 6px; text-align: center;">(Отображены первые 150 реплик для экономии ресурсов)</div>
                {% endif %}
            </details>

            <div style="display: flex; gap: 10px; margin-top: 14px;">
                <a href="/download_script" class="btn-action-small" style="text-decoration: none; display: inline-block;">📥 Скачать script.json</a>
            </div>
        </div>
        {% endif %}

        <!-- 3. Музыкальные отбивки между главами (Джинглы) -->
        <div class="card">
            <h2>3. Музыкальные отбивки между главами (Джинглы)</h2>
            <div style="font-size: 13px; color: #aaa; margin-bottom: 12px;">
                Короткие инструментальные интерлюдии с мягким затуханием (fade out) на границах глав:
            </div>

            {% for j_id, j_info in jingles.items() %}
            <div class="jingle-item">
                <label style="cursor: pointer; display: flex; align-items: center; gap: 10px;">
                    <input type="radio" name="jingleRadio" value="{{ j_id }}" {{ 'checked' if jingle_style == j_id }} onchange="setJingle('{{ j_id }}')" style="accent-color: #ff6b6b; width: 18px; height: 18px;">
                    <div>
                        <b style="color: #fff;">{{ j_info.name }}</b>
                        <div style="color: #888; font-size: 12px;">{{ j_info.desc }}</div>
                    </div>
                </label>
                {% if j_id != 'none' %}
                <button class="btn-play" onclick="playJingle('{{ j_id }}')">▶ Послушать</button>
                {% endif %}
            </div>
            <div id="jingle-player-{{ j_id }}" style="padding: 0 8px;"></div>
            {% endfor %}
        </div>

        <!-- 4. Настройка голосов -->
        <div class="card">
            <h2>4. Каталог голосов ({{ voices|length }})</h2>
            <div style="color: #4dabf7; font-weight: 500; margin-bottom: 16px; background: rgba(77,171,247,0.1); padding: 10px 14px; border-radius: 8px; border-left: 4px solid #4dabf7; display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
                <div>
                    📖 Основной голос рассказчика (авторский текст):
                    <strong style="color: #fcc419; font-size: 15px; margin-left: 4px;">{{ voices[narrator].name }} ({{ '👨 Мужской' if voices[narrator].gender == 'male' else '👩 Женский' }})</strong>
                </div>
                <span class="badge-engine {{ voices[narrator].engine }}">{{ voice_groups[voices[narrator].group].name }}</span>
            </div>
            <div style="font-size: 12px; color: #aaa; margin-bottom: 14px;">
                Галочка: голос участвует в автоматической раздаче персонажам. Главным героям достаются самые непохожие голоса.
                Edge в автоматическую раздачу не входит: это облако, и если оно не ответит, реплику прочитает запасной голос Silero.
            </div>

            {% for gid, ginfo in voice_groups.items() %}
            <details class="engine-group" {{ 'open' if gid != 'silero_cis' }}>
                <summary class="engine-group-header {{ gid }}" style="cursor: pointer; list-style: none;">
                    <div class="engine-group-title">
                        <span>{{ ginfo.name }}</span>
                        {% set n = voices.values()|selectattr('group', 'equalto', gid)|list|length %}
                        <span class="voice-id-tag">{{ n }} {{ 'голос' if n % 10 == 1 and n % 100 != 11 else ('голоса' if n % 10 in [2, 3, 4] and n % 100 not in [12, 13, 14] else 'голосов') }}</span>
                    </div>
                    <div class="engine-group-desc">{{ ginfo.desc }}</div>
                </summary>

                {% for vid, info in voices.items() if info.group == gid %}
                <div class="voice-item {{ 'disabled' if vid in excluded }}" id="voice-{{ vid }}">
                    <button class="voice-toggle {{ 'on' if vid not in excluded }}"
                            onclick="toggleVoice('{{ vid }}')"
                            title="Включить / отключить голос для автоматической раздачи персонажам"
                            id="toggle-{{ vid }}"></button>
                    <div class="voice-info">
                        <div class="voice-header-row">
                            <span class="voice-name">{{ info.name }}</span>
                            <span class="badge-gender {{ info.gender }}">{{ '👨 Мужской' if info.gender == 'male' else '👩 Женский' }}</span>
                            <span class="badge-engine {{ info.engine }}">{{ ginfo.name }}</span>
                            <span class="voice-id-tag">{{ vid }} · {{ info.f0 }} Гц</span>
                        </div>
                        <div class="voice-desc">{{ info.desc }}</div>
                    </div>
                    <div class="voice-actions">
                        <button class="btn-narrator {{ 'active' if vid == narrator }}"
                                onclick="setNarrator('{{ vid }}')"
                                id="narrator-btn-{{ vid }}">
                            {{ '⭐ Рассказчик' if vid == narrator else 'Сделать рассказчиком' }}
                        </button>
                        <button class="btn-play" onclick="playSample('{{ vid }}')" id="play-{{ vid }}">
                            ▶ Послушать
                        </button>
                    </div>
                </div>
                <div id="player-{{ vid }}" style="padding: 0 8px 6px 8px;"></div>
                {% endfor %}
            </details>
            {% endfor %}

            <!-- Общий словарь ударений -->
            <details style="margin-top: 18px; border: 1px solid #2d2d50; border-radius: 8px; padding: 10px 14px; background: #18182e;">
                <summary style="cursor: pointer; font-weight: bold; font-size: 14px; color: #4dabf7; user-select: none;">
                    📚 Общий словарь ударений для всех книг ({{ common_count }} форм)
                </summary>
                <p style="font-size: 12px; color: #888; margin: 8px 0;">
                    Формат: <code>слово = сл+ово</code> применяется только к этой форме слова;
                    <code>слово = сл+ово *</code> со звёздочкой ко всем падежам. Строки с # не применяются.
                    Словарь книги важнее общего. Edge ставит ударения сам и словари не использует.
                </p>
                <textarea id="commonStressText" spellcheck="false" style="width: 100%; min-height: 260px; background: #10101e; color: #e0e0e0; border: 1px solid #2d2d50; border-radius: 6px; padding: 8px; font: 13px/1.5 ui-monospace, Consolas, monospace;">{{ common_stress_text }}</textarea>
                <div style="display: flex; gap: 10px; align-items: center; margin-top: 8px;">
                    <button class="btn-action-small" onclick="saveStress('common')">💾 Сохранить общий словарь</button>
                    <span id="commonStressSaved" style="font-size: 12px; color: #51cf66;"></span>
                </div>
            </details>
        </div>

        <!-- 5. Выбор выходного формата -->
        <div class="card">
            <h2>5. Формат и скорость чтения</h2>
            <div style="display: flex; flex-direction: column; gap: 8px;">
                <label class="format-radio-label">
                    <input type="radio" name="formatRadio" value="both" {{ 'checked' if export_format == 'both' }} onchange="setFormat('both')">
                    <div>
                        <b>📦 Оба формата (MP3 + M4B) — Рекомендуется</b>
                        <div style="color: #888; font-size: 12px;">Создаст универсальный MP3 и аудиокнигу M4B с интерактивными главами и обложкой</div>
                    </div>
                </label>
                <label class="format-radio-label">
                    <input type="radio" name="formatRadio" value="mp3" {{ 'checked' if export_format == 'mp3' }} onchange="setFormat('mp3')">
                    <div>
                        <b>🎵 Только MP3</b>
                        <div style="color: #888; font-size: 12px;">Классический файл для любых магнитол, плееров и старых телефонов</div>
                    </div>
                </label>
                <label class="format-radio-label">
                    <input type="radio" name="formatRadio" value="m4b" {{ 'checked' if export_format == 'm4b' }} onchange="setFormat('m4b')">
                    <div>
                        <b>📚 Только M4B</b>
                        <div style="color: #888; font-size: 12px;">Специализированный контейнер аудиокниг (Smart AudioBook Player, Apple Books)</div>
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
                <div style="color: #888; font-size: 12px; margin-top: 8px;">
                    Голос не становится выше или ниже, меняется только темп, паузы между репликами тоже. Отбивки между главами звучат как есть.
                    Уже озвученные фразы берутся из кэша, поэтому пересобрать книгу на другой скорости можно быстро.
                </div>
                <div class="speed-actions">
                    <button class="btn-play" onclick="playSpeedSample()">▶ Послушать рассказчика на этой скорости</button>
                    <button class="btn-play" onclick="resetSpeed()" {{ 'disabled' if is_running }}>↺ Обычная скорость</button>
                </div>
                <div id="speed-player" style="padding: 0 4px;"></div>
            </div>
        </div>

        <!-- 6. Запуск -->
        <div class="card">
            <h2>6. Запуск озвучки</h2>
            <button class="btn-start" id="btnStart" onclick="startSynthesis()"
                    {{ 'disabled' if is_running or not file_name }}>
                {{ 'Идёт озвучка...' if is_running else 'Начать озвучку (CPU Mode)' }}
            </button>
            <button class="btn-action-small" id="btnCancel" onclick="cancelJob()"
                    style="margin-top: 10px; {{ '' if is_running else 'display:none;' }}">✖ Отменить озвучку</button>
            <div style="font-size: 12px; color: #888; margin-top: 8px;">
                Озвучка идёт в отдельном сервисе: можно закрыть страницу, перезапуск бота или веба её не прервёт.
            </div>
        </div>

        <!-- 7. Прогресс и Результат -->
        <div class="card" id="progressCard" style="{{ '' if is_running or progress_lines else 'display:none' }}">
            <h2>
                Прогресс
                <span class="status-badge {{ 'status-running' if is_running else 'status-idle' }}" id="statusBadge">
                    {{ 'В работе' if is_running else current_stage }}
                </span>
            </h2>
            <div class="progress-bar-outer"><div class="progress-bar-inner" id="progressBar"></div></div>
            <div class="log-box" id="logBox">
                {% for line in progress_lines %}
                <div class="log-line {{ 'highlight' if 'ГОТОВО' in line or 'M4B ГОТОВ' in line or 'MP3 ГОТОВ' in line else '' }}">
                    {{ line }}
                </div>
                {% endfor %}
            </div>

            <div id="downloadArea" style="margin-top: 16px; {{ '' if result_mp3 or result_m4b else 'display:none' }}">
                <h3 style="color:#51cf66; margin-bottom:8px">Готово к скачиванию:</h3>
                <div id="downloadButtons">
                    {% if result_mp3 %}
                    <a href="/download/mp3" class="btn-download">🎵 Скачать MP3</a>
                    {% endif %}
                    {% if result_m4b %}
                    <a href="/download/m4b" class="btn-download m4b">📚 Скачать M4B (с главами)</a>
                    {% endif %}
                </div>
            </div>
        </div>
    </div>

    <script>
        let pollTimer = null;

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
                    else { alert('Ошибка: ' + data.error); if (btn) { btn.disabled = false; btn.textContent = 'Начать озвучку (CPU Mode)'; } }
                })
                .catch(err => {
                    alert('Не удалось загрузить файл: ' + err);
                    if (btn) { btn.disabled = false; btn.textContent = 'Начать озвучку (CPU Mode)'; }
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
                if (!d.ok) { el.style.color = '#ff6b6b'; el.textContent = d.error; return; }
                el.style.color = d.bad.length ? '#fcc419' : '#51cf66';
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

        function setJingle(style) {
            fetch('/set_jingle', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ jingle: style })
            });
        }

        function speedText(v) {
            v = Math.round(parseFloat(v) * 100) / 100;
            if (Math.abs(v - 1) < 0.001) return 'обычная (1×)';
            const pct = Math.round(Math.abs(v - 1) * 100);
            return v + '× (' + (v > 1 ? 'быстрее' : 'медленнее') + ' на ' + pct + '%)';
        }

        function showSpeed(v) {
            document.getElementById('speedValue').textContent = speedText(v);
            const a = document.querySelector('#speed-player audio');
            if (a) a.playbackRate = parseFloat(v);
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
            // Браузер меняет темп так же, как сборка: без смены высоты голоса (preservesPitch)
            const box = document.getElementById('speed-player');
            box.innerHTML = '<audio controls autoplay style="width:100%; margin-top:8px;" src="/sample/{{ narrator }}"></audio>';
            const a = box.querySelector('audio');
            a.preservesPitch = true;
            a.playbackRate = parseFloat(document.getElementById('speedRange').value);
            a.addEventListener('play', () => { a.playbackRate = parseFloat(document.getElementById('speedRange').value); });
            a.play().catch(() => {});
        }

        function setSeries() {
            fetch('/set_series', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ series: document.getElementById('seriesInput').value })
            }).then(r => r.json()).then(d => {
                const el = document.getElementById('seriesSaved');
                el.style.color = d.ok ? '#51cf66' : '#ff6b6b';
                el.textContent = d.ok ? (d.series ? 'Серия: ' + d.series : 'Серия определится по книге') : d.error;
            });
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

        function updateCharacterVoice(name, voice) {
            fetch('/update_character_voice', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ character: name, voice: voice })
            }).then(r => r.json()).then(data => {
                if (data.ok) location.reload();
            });
        }

        function updateLineText(index, text) {
            fetch('/update_script_line', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ index: index, text: text })
            });
        }

        function updateLineVoice(index, voice) {
            fetch('/update_script_line', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ index: index, voice: voice })
            });
        }

        function deleteLine(index) {
            if (!confirm('Удалить эту строку из сценария?')) return;
            fetch('/delete_script_line', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ index: index })
            }).then(r => r.json()).then(data => {
                if (data.ok) {
                    const row = document.getElementById('row-' + index);
                    if (row) row.remove();
                }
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
                .then(data => { if (data.ok) location.reload(); });
        }

        function playSample(vid) {
            const container = document.getElementById('player-' + vid);
            if (container.innerHTML) {
                container.innerHTML = '';
                return;
            }
            container.innerHTML = `
                <audio controls autoplay style="width:100%; margin-top:8px;">
                    <source src="/sample/${vid}">
                </audio>
            `;
        }

        function playJingle(style) {
            const container = document.getElementById('jingle-player-' + style);
            if (container.innerHTML) {
                container.innerHTML = '';
                return;
            }
            container.innerHTML = `
                <audio controls autoplay style="width:100%; margin-top:6px;">
                    <source src="/sample_jingle/${style}" type="audio/wav">
                </audio>
            `;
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
                    if (data.running) {
                        badge.className = 'status-badge status-running';
                        btn.disabled = true;
                        btn.textContent = 'Идёт озвучка (' + data.percent + '%' + (data.eta ? ', ' + data.eta : '') + ')...';
                    } else {
                        badge.className = 'status-badge status-idle';
                        btn.disabled = false;
                        btn.textContent = 'Начать озвучку (CPU Mode)';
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

        {% if is_running %}
        pollProgress();
        {% endif %}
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
PERSISTED = ("file", "file_name", "narrator", "excluded", "export_format", "jingle_style", "speed", "analysis_mode",
             "analysis_job", "synth_job", "loaded_analysis", "import_note")


def save_state() -> None:
    data = {k: (sorted(state[k]) if isinstance(state.get(k), set) else state.get(k)) for k in PERSISTED}
    with open(STATE_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(STATE_FILE + ".tmp", STATE_FILE)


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
    state["excluded"] = set(state.get("excluded") or [])
    state["speed"] = config.normalize_speed(state.get("speed", config.DEFAULT_SPEED))
    if state.get("narrator") not in config.VOICE_CATALOG:
        state["narrator"] = config.DEFAULT_NARRATOR_VOICE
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
    char_list = []
    for item in script_data:
        spk = item.get("speaker") or "Рассказчик"
        if not any(c["name"] == spk for c in char_list):
            char_list.append({"name": spk, "gender": item.get("gender", "male"), "count": counts[spk],
                              "voice": item.get("voice", state["narrator"])})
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
    _sync_jobs()
    stress_text = _stress_text()
    common_stress_text = _common_stress_text()
    return render_template_string(
        HTML_TEMPLATE,
        file_name=state["file_name"],
        narrator=state["narrator"],
        voices=config.VOICE_CATALOG,
        voice_groups=config.VOICE_GROUPS,
        project_name=config.PROJECT_NAME,
        is_analyzing=state.get("is_analyzing", False),
        error=state.get("error"),
        import_note=state.get("import_note"),
        stress_text=stress_text,
        stress_disputed=stress_text.count("<- проверьте"),
        common_stress_text=common_stress_text,
        series_input=state.get("series", ""),
        series_all=_series_list(),
        book_series=_book_series(),
        common_count=len(_parse_stress(common_stress_text)),
        excluded=state["excluded"],
        export_format=state["export_format"],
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


@app.route('/set_format', methods=['POST'])
def set_format():
    fmt = request.json.get("format", "both")
    if fmt in ("both", "mp3", "m4b"):
        state["export_format"] = fmt
        return jsonify(ok=True, format=fmt)
    return jsonify(ok=False, error="Неизвестный формат")


@app.route('/set_jingle', methods=['POST'])
def set_jingle():
    j = request.json.get("jingle", "none")
    if j in getattr(config, "JINGLE_STYLES", {}):
        state["jingle_style"] = j
        return jsonify(ok=True, jingle=j)
    return jsonify(ok=False, error="Неизвестный стиль джингла")


@app.route('/set_speed', methods=['POST'])
def set_speed():
    raw = (request.json or {}).get("speed")
    try:
        float(raw)
    except (TypeError, ValueError):
        return jsonify(ok=False, error="Скорость должна быть числом")
    state["speed"] = config.normalize_speed(raw)
    return jsonify(ok=True, speed=state["speed"], label=config.speed_label(state["speed"]))


@app.route('/set_series', methods=['POST'])
def set_series():
    name = re.sub(r"\s+", " ", str((request.json or {}).get("series", ""))).strip()[:100]
    state["series"] = name
    return jsonify(ok=True, series=name)


@app.route('/set_analysis_mode', methods=['POST'])
def set_analysis_mode():
    m = request.json.get("mode", "hybrid")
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
         "excluded": sorted(state["excluded"]), "series": state.get("series", "")},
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
    text = (request.json or {}).get("text", "")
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
    text = (request.json or {}).get("text", "")
    if len(text) > 2_000_000:
        return jsonify(ok=False, error="Слишком большой словарь")
    stress_dict.write_common(text)
    return jsonify(ok=True, **_stress_check(text))


def _save_script() -> None:
    with open(_script_path(state["file"]), "w", encoding="utf-8") as f:
        json.dump(state["script"], f, ensure_ascii=False, indent=2)


@app.route('/update_character_voice', methods=['POST'])
def update_character_voice():
    data = request.json or {}
    char_name, new_voice = data.get("character"), data.get("voice")
    if not char_name or not new_voice or new_voice not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Некорректные параметры")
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
    data = request.json or {}
    idx = data.get("index")
    if idx is None or not state.get("script") or idx >= len(state["script"]):
        return jsonify(ok=False, error="Неверный индекс")
    if "text" in data:
        state["script"][idx]["text"] = data["text"]
    if "voice" in data and data["voice"] in config.VOICE_CATALOG:
        state["script"][idx]["voice"] = data["voice"]
    _save_script()
    return jsonify(ok=True)


@app.route('/delete_script_line', methods=['POST'])
def delete_script_line():
    data = request.json or {}
    idx = data.get("index")
    if idx is None or not state.get("script") or idx >= len(state["script"]):
        return jsonify(ok=False, error="Неверный индекс")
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
    p = os.path.join(config.PROJECT_ROOT, "assets", "jingles", f"jingle_{os.path.basename(style)}.wav")
    if os.path.exists(p):
        return send_file(p, mimetype="audio/wav")
    return "Not found", 404


@app.route('/toggle/<voice_id>', methods=['POST'])
def toggle(voice_id):
    if voice_id not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Неизвестный голос")
    if voice_id in state["excluded"]:
        state["excluded"].discard(voice_id)
        return jsonify(ok=True, enabled=True)
    remaining = set(config.VOICE_CATALOG.keys()) - state["excluded"] - {voice_id}
    if not remaining:
        return jsonify(ok=False, error="Нельзя отключить все голоса!")
    state["excluded"].add(voice_id)
    return jsonify(ok=True, enabled=False)


@app.route('/narrator/<voice_id>', methods=['POST'])
def set_narrator(voice_id):
    if voice_id not in config.VOICE_CATALOG:
        return jsonify(ok=False, error="Неизвестный голос")
    state["narrator"] = voice_id
    return jsonify(ok=True)


@app.route('/sample/<voice_id>')
def sample(voice_id):
    if voice_id not in config.VOICE_CATALOG:
        return "Not found", 404
    path = os.path.join(config.VOICE_SAMPLES_DIR, f"{voice_id}.mp3")
    if not os.path.exists(path) or os.path.getsize(path) < 1000:
        try:
            global _engine
            from src.tts_engine import TTSEngine, save_voice_sample
            if _engine is None:
                _engine = TTSEngine()
            save_voice_sample(_engine, voice_id, path)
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
         "speed": config.normalize_speed(state.get("speed", config.DEFAULT_SPEED)),
         "excluded": sorted(state["excluded"]),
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

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    print(f"{config.PROJECT_NAME} Web UI (waitress) запущена на порту {port}", flush=True)
    try:
        from waitress import serve
        serve(app, host='0.0.0.0', port=port, threads=8)
    except ImportError:
        print("waitress не установлен, запускаю встроенный сервер Flask", flush=True)
        app.run(host='0.0.0.0', port=port, debug=False)
