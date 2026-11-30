#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Приём заявок и расчётов с сайта skadon.ru.
Слушает 127.0.0.1:8787, за ним Caddy. Без внешних зависимостей.

  POST /api/lead   — JSON, до 64 КБ
  GET  /api/health — проверка

Заявки и расчёты сохраняются в локальной очереди перед отправкой.
"""
from base64 import b64decode
from contextlib import closing
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime, timezone, timedelta
from threading import BoundedSemaphore, Lock, Thread

import mail_delivery

HOST      = os.environ.get('LEAD_HOST', '127.0.0.1')
PORT      = int(os.environ.get('LEAD_PORT', '8787'))
DB        = Path(os.getenv('STATE_DIRECTORY', '/var/lib/skadon')) / 'mail-queue.sqlite'
ORIGIN    = os.getenv('LEAD_ORIGIN', 'https://skadon.ru')
FORMS_ENABLED = os.getenv('LEAD_FORMS_ENABLED') == '1'
MAX_BODY  = 64 * 1024
MAX_FILE  = 4 * 1024 * 1024
MAX_QUEUE = 128 * 1024 * 1024
RATE_N    = 12            # заявок с одного IP
RATE_WIN  = 600           # за 10 минут

MSK  = timezone(timedelta(hours=3))
hits = {}
rate_lock = Lock()
slots = BoundedSemaphore(4)

def now():
    return datetime.now(MSK)

def allowed(ip):
    t = time.time()
    with rate_lock:
        if len(hits) >= 4000:
            for addr, stamps in list(hits.items()):
                if t - stamps[-1] >= RATE_WIN:
                    del hits[addr]
            if ip not in hits and len(hits) >= 4000:
                return False
        q = [stamp for stamp in hits.get(ip, []) if t - stamp < RATE_WIN]
        if len(q) >= RATE_N:
            return False
        hits[ip] = [*q, t]
        return True

def clean(v, n=400):
    if v is None:
        return ''
    s = str(v).replace('\r', ' ').replace('\x00', '')
    s = re.sub(r'[‪-‮⁦-⁩]', '', s)
    return s[:n].strip()

def rub(n):
    try:
        return '{:,.0f}'.format(float(n)).replace(',', ' ') + ' ₽'
    except Exception:
        return '—'

def as_text(d):
    """человекочитаемое письмо"""
    kind = clean(d.get('kind'), 40) or 'lead'
    L = []
    if kind == 'calc':
        L.append('РАСЧЁТ С САЙТА')
        L.append('')
        L.append('Объект:  ' + clean(d.get('obj'), 80))
        L.append('Регион:  ' + clean(d.get('region'), 80))
        L.append('Расчёт:  ' + ('с НДС' if d.get('nds') else 'без НДС'))
        rows = d.get('rows') or []
        if isinstance(rows, list) and rows:
            L.append('')
            L.append('Работы:')
            for r in rows[:40]:
                if not isinstance(r, dict):
                    continue
                vol = r.get('vol')
                L.append('  · {n} — {v} {u} × {p} = {s}'.format(
                    n=clean(r.get('n'), 90),
                    v=(clean(vol, 20) if vol else '—'),
                    u=clean(r.get('u'), 8),
                    p=rub(r.get('price')),
                    s=(rub(r.get('sum')) if r.get('sum') else '—')))
        inc = d.get('inc')
        if isinstance(inc, list) and inc:
            L.append('')
            L.append('Входит: ' + ', '.join(clean(x, 40) for x in inc[:20]))
        if d.get('lo'):
            L.append('')
            L.append('Итого:   ' + rub(d.get('lo')) + ' – ' + rub(d.get('hi')))
        if d.get('how'):
            L.append('')
            L.append('Клиент сохранил как: ' + clean(d.get('how'), 10))
    else:
        L.append('ОТКЛИК НА ВАКАНСИЮ' if kind == 'job' else 'ЗАЯВКА С САЙТА')
        L.append('')
        labels = {'name': 'Имя', 'phone': 'Телефон', 'email': 'Почта', 'prof': 'Профессия',
                  'exp': 'Опыт', 'where': 'Регион', 'crew': 'Формат', 'msg': 'Проект',
                  'text': 'Сообщение', 'about': 'Навыки'}
        for k, label in labels.items():
            if d.get(k):
                L.append('{}: {}'.format(label, clean(d.get(k), 900)))
    L.append('')
    L.append('—')
    L.append('Страница: ' + clean(d.get('page'), 120))
    L.append('Время:    ' + now().strftime('%d.%m.%Y %H:%M МСК'))
    return '\n'.join(L)

def subject(d):
    if clean(d.get('kind'), 40) == 'calc':
        obj = clean(d.get('obj'), 40) or 'объект'
        if d.get('lo'):
            return 'Расчёт с сайта · {} · {} – {}'.format(obj, rub(d.get('lo')), rub(d.get('hi')))
        return 'Расчёт с сайта · ' + obj
    who = clean(d.get('name'), 40) or clean(d.get('phone'), 40) or 'без имени'
    return ('Отклик на вакансию · ' if d.get('kind') == 'job' else 'Заявка с сайта · ') + who


def connect():
    database = sqlite3.connect(DB, timeout=5)
    database.execute('PRAGMA secure_delete=ON')
    return database


def initialize():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS outbox (id TEXT PRIMARY KEY, created REAL NOT NULL, '
                   'due REAL, subject TEXT NOT NULL, body TEXT NOT NULL, filename TEXT, payload BLOB)')


def enqueue(data, filename, attachment):
    stamp = time.time()
    title = ' '.join(subject(data).splitlines())
    body = as_text(data)
    identifier = uuid.uuid4().hex
    with closing(connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM outbox WHERE due IS NULL AND created<?', (stamp - 30 * 86400,))
        count, size = db.execute('SELECT count(*), coalesce(sum(length(payload)),0) '
                                 'FROM outbox WHERE due IS NOT NULL').fetchone()
        if count >= 2000 or size + len(attachment or b'') > MAX_QUEUE:
            return False
        db.execute('INSERT INTO outbox VALUES (?,?,?,?,?,?,?)',
                   (identifier, stamp, stamp, title, body, filename, attachment))
    return True


def deliver_lead():
    with closing(connect()) as db:
        row = db.execute('SELECT id, subject, body, filename, payload FROM outbox '
                         'WHERE due<=? ORDER BY due LIMIT 1', (time.time(),)).fetchone()
        if row is None:
            return False
        identifier, title, body, filename, attachment = row
        sent = mail_delivery.send('lead-' + identifier, title, body, filename, attachment)
        with db:
            if sent:
                db.execute('UPDATE outbox SET due=NULL,payload=NULL WHERE id=?', (identifier,))
            else:
                db.execute('UPDATE outbox SET due=? WHERE id=?', (time.time() + 120, identifier))
    return True


def project_copy(data, size):
    kind = data.get('kind', 'lead')
    if kind not in ('lead', 'job', 'calc'):
        raise ValueError
    encoded = data.get('file')
    if size > MAX_BODY and not (kind == 'calc' and isinstance(encoded, str)):
        raise ValueError
    if kind != 'calc':
        digits = re.sub(r'\D', '', clean(data.get('phone'), 40))
        if not clean(data.get('name'), 100) or not 7 <= len(digits) <= 15 or encoded:
            raise ValueError
    if not encoded:
        return None, None
    format_name = data.get('how')
    signature = {'pdf': b'%PDF-', 'png': b'\x89PNG\r\n\x1a\n'}.get(format_name)
    if signature is None or not isinstance(encoded, str):
        raise ValueError
    attachment = b64decode(encoded, validate=True)
    if not attachment.startswith(signature) or len(attachment) > MAX_FILE:
        raise ValueError
    return 'raschet-tesseract.' + format_name, attachment


class H(BaseHTTPRequestHandler):
    server_version = 'skadon-lead'
    timeout = 20

    def log_message(self, fmt, *a):
        print('%s %s' % (now().strftime('%H:%M:%S'), fmt % a), flush=True)

    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _ip(self):
        return (self.headers.get('X-Forwarded-For', '').split(',')[0].strip()
                or self.client_address[0])

    def do_GET(self):
        if self.path.rstrip('/') == '/api/health':
            self._send(200, {'ok': True, 'smtp': mail_delivery.configured(), 'forms': FORMS_ENABLED})
        else:
            self._send(404, {'ok': False})

    def do_POST(self):
        if self.path.rstrip('/') != '/api/lead':
            return self._send(404, {'ok': False})
        if self.headers.get('Origin') != ORIGIN:
            return self._send(403, {'ok': False})
        if self.headers.get_content_type() != 'application/json' or self.headers.get('Transfer-Encoding'):
            return self._send(415, {'ok': False})
        ip = self._ip()
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if not 0 < n <= MAX_BODY + ((MAX_FILE + 2) // 3) * 4:
            return self._send(413, {'ok': False, 'error': 'bad size'})
        if not allowed(ip) or not slots.acquire(blocking=False):
            return self._send(429, {'ok': False, 'error': 'too many'})
        try:
            raw = self.rfile.read(n)
            if len(raw) != n:
                raise ValueError
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError
            if data.get('hp'):
                return self._send(202, {'ok': True})
            if data.get('kind', 'lead') in ('lead', 'job') and not FORMS_ENABLED:
                return self._send(503, {'ok': False})
            filename, attachment = project_copy(data, n)
            if enqueue(data, filename, attachment):
                return self._send(202, {'ok': True})
            return self._send(503, {'ok': False})
        except (ValueError, TypeError, RecursionError):
            return self._send(400, {'ok': False, 'error': 'bad json'})
        except TimeoutError:
            return self._send(408, {'ok': False})
        except (sqlite3.Error, OSError) as error:
            logging.warning('Could not queue a lead: %s', type(error).__name__)
            return self._send(503, {'ok': False})
        finally:
            slots.release()


if __name__ == '__main__':
    os.umask(0o077)
    initialize()
    Thread(target=mail_delivery.work, args=(deliver_lead,), daemon=True).start()
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
