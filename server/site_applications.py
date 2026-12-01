"""Validation and presentation for the site's contact forms."""

import re

CONSENT = "skadon-forms-v1"
MAX_METADATA = 16 * 1024
TITLES = {"lead": "Заявка на проект", "job": "Отклик на вакансию",
          "calc": "Заявка с расчётом", "project": "Заявка с проектным файлом"}
FIELDS = {
    "name": ("Имя", 100), "phone": ("Телефон", 40), "region": ("Регион", 100),
    "prof": ("Профессия", 100), "exp": ("Опыт", 100), "where": ("Где готов работать", 100),
    "crew": ("Формат работы", 100), "about": ("Навыки", 900),
    "msg": ("Комментарий", 900), "object": ("Тип объекта", 100),
    "calculation_region": ("Регион расчёта", 100), "estimate": ("Итого по расчёту", 100),
}
KINDS = {
    "lead": ("msg",), "job": ("prof", "exp", "where", "crew", "about"),
    "calc": ("object", "calculation_region", "estimate", "msg"), "project": ("msg",),
}
PAGE = {"lead": "/", "job": "/jobs.html", "calc": "/calc.html", "project": "/calc.html"}


def normalize(metadata, extension):
    if not isinstance(metadata, dict) or metadata.get("consent") != CONSENT:
        raise ValueError("consent")
    kind = metadata.get("kind")
    if kind not in KINDS:
        raise ValueError("kind")
    if ((kind == "calc" and extension != "pdf") or (kind == "project" and extension == "none")
            or (kind in {"lead", "job"} and extension != "none")):
        raise ValueError("extension")
    form = {"kind": kind, "consent": CONSENT}
    for key in ("name", "phone", "region", *KINDS[kind]):
        value = metadata.get(key, "")
        if not isinstance(value, str):
            raise ValueError("field type")
        value = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", value).strip()
        if len(value) > FIELDS[key][1]:
            raise ValueError("field length")
        if value:
            form[key] = value
    phone = form.get("phone", "")
    if (not form.get("name") or not form.get("region") or not re.fullmatch(r"\+?[0-9 ()-]+", phone)
            or not 7 <= len(re.sub(r"\D", "", phone)) <= 15):
        raise ValueError("contact")
    return form


def message(form, receipt):
    kind = form["kind"]
    title = TITLES[kind]
    lines = [title, ""]
    lines.extend(f"{label}: {form[key]}" for key, (label, _) in FIELDS.items() if key in form)
    lines.extend(("", f"Страница: https://skadon.ru{PAGE[kind]}", f"Номер заявки: {receipt}"))
    return f"{title} · {receipt[:12]}", "\n".join(lines) + "\n"
