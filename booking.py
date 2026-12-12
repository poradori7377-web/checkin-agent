import io
import json
import os
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pypdf import PdfReader


class Reservation(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')

    property_name: str = Field(min_length=1, max_length=100)
    guest: str = Field(min_length=1, max_length=100)
    reference: str = Field(min_length=1, max_length=80)
    check_in: date
    check_out: date | None = None
    hotel_reference: str = Field(default='', max_length=80)
    arrival: str = Field(default='', pattern=r'^(?:[0-1]\d|2[0-3]):[0-5]\d$|^$')
    language: Literal['ko', 'en', 'ja'] = 'ko'
    international: bool = False
    precheckin_url: str = Field(default='', max_length=2048)

    @field_validator('precheckin_url')
    @classmethod
    def validate_precheckin_url(cls, value):
        if not value:
            return value
        parsed = urlsplit(value)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('사전 체크인 링크는 숙소가 안내한 HTTPS 주소여야 해요.')
        return value

    @model_validator(mode='after')
    def validate_stay_dates(self):
        if self.check_out and self.check_out <= self.check_in:
            raise ValueError('퇴실 날짜는 입실 날짜보다 뒤여야 해요.')
        return self


class BookingIntent(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')

    property_name: str = Field(min_length=1, max_length=100)
    guest: str = Field(min_length=1, max_length=100)
    check_in: date
    check_out: date
    traveler_email: str = Field(default='', max_length=254,
        pattern=r'^(?:[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)?$')

    @model_validator(mode='after')
    def validate_stay_dates(self):
        if self.check_out <= self.check_in:
            raise ValueError('퇴실 날짜는 입실 날짜보다 뒤여야 해요.')
        return self


class Delivery(BaseModel):
    property_email: str = Field(default='', max_length=254, pattern=r'^(?:[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)?$')
    traveler_email: str = Field(default='', max_length=254, pattern=r'^(?:[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)?$')


SAMPLE_TEXT = '''숙소: 하버 교토 호텔
투숙객: 김하늘
예약번호: KYOTO-2048
숙소 확인번호: KYOTO-2048
체크인: {date}
체크아웃: {check_out}
도착 예정: 23:00
문의 언어: 일본어
해외 숙소: 예'''


def sample_text():
    today = datetime.now(timezone(timedelta(hours=9))).date()
    return SAMPLE_TEXT.format(date=today + timedelta(days=2), check_out=today + timedelta(days=5))


FIELD_LABELS = {
    'property_name': r'숙소(?:명)?|호텔명|hotel(?: name)?|property(?: name)?|施設名|宿泊施設',
    'guest': r'투숙객(?:명)?|예약자(?:명)?|guest(?: name)?|宿泊者(?:名)?',
    'reference': r'예약\s*(?:번호|ID)|(?:booking|reservation)\s*(?:reference|number|ID|no\.?)|予約番号',
    'check_in': r'체크\s*인(?:\s*날짜)?|check[ -]?in(?: date)?|チェックイン(?:日)?',
    'check_out': r'체크\s*아웃(?:\s*날짜)?|check[ -]?out(?: date)?|チェックアウト(?:日)?',
    'hotel_reference': r'숙소\s*(?:확정|확인)\s*번호|hotel confirmation (?:number|no\.?|reference)|宿泊施設確認番号',
    'arrival': r'도착\s*예정(?:\s*시각)?|arrival(?: time)?|到着予定(?:時刻)?',
    'language': r'문의\s*언어|language|言語',
    'international': r'해외\s*숙소|international',
    'precheckin_url': r'숙소\s*사전\s*체크인\s*링크|hotel pre-check-in URL|事前チェックインURL',
    'property_email': r'숙소\s*(?:이메일|메일)|hotel\s*e-?mail|property\s*e-?mail|施設のメールアドレス',
}


def extract(text):
    values = {}
    for field, labels in FIELD_LABELS.items():
        match = re.search(rf'^\s*(?:{labels})[ \t]*[:：][ \t]*([^\r\n]+)', text, re.I | re.M)
        if match:
            values[field] = match[1].strip()

    for field in ('check_in', 'check_out'):
        value = read_date(values.pop(field, ''))
        if value:
            values[field] = value

    arrival_text = values.get('arrival', '')
    match = re.search(r'\b(\d{1,2}):(\d{2})\s*(AM|PM)?\b', arrival_text, re.I)
    if match and int(match[1]) < 24 and int(match[2]) < 60:
        hour = int(match[1])
        if match[3]:
            hour = hour % 12 + (12 if match[3].upper() == 'PM' else 0)
        values['arrival'] = f'{hour:02d}:{match[2]}'
    else:
        hour = re.search(r'(\d{1,2})\s*時', arrival_text)
        values['arrival'] = f'{int(hour[1]):02d}:00' if hour and int(hour[1]) < 24 else ''
    found_language = values.get('language', '').lower()
    values['language'] = {'일본어': 'ja', '日本語': 'ja', 'japanese': 'ja', 'ja': 'ja',
                          '영어': 'en', 'english': 'en', 'en': 'en'}.get(found_language, 'ko')
    values['international'] = values.get('international', '').lower() in ('예', 'yes', 'true')
    email = values.pop('property_email', '')
    if email:
        try:
            values['property_email'] = Delivery(property_email=email).property_email
        except ValueError:
            pass
    return values


def read_date(value):
    value = value.strip()
    match = re.search(r'(\d{4})\D{1,6}(\d{1,2})\D{1,6}(\d{1,2})(?!\d)', value)
    parts = match.groups() if match else None
    if not parts:
        match = re.search(r'(\d{1,2})[./-](\d{1,2})[./-](\d{4})', value)
        parts = (match[3], match[1], match[2]) if match else None
    if not parts:
        months = {'january':1,'jan':1,'february':2,'feb':2,'march':3,'mar':3,'april':4,'apr':4,
                  'may':5,'june':6,'jun':6,'july':7,'jul':7,'august':8,'aug':8,'september':9,'sep':9,
                  'october':10,'oct':10,'november':11,'nov':11,'december':12,'dec':12}
        english = re.search(r'([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?[,]?\s+(\d{4})', value)
        japanese = re.search(r'(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日?', value)
        korean = re.search(r'(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일', value)
        if english and english[1].lower() in months:
            parts = (english[3], months[english[1].lower()], english[2])
        elif japanese or korean:
            parts = (japanese or korean).groups()
    try:
        return date(*(int(part) for part in parts)).isoformat() if parts else None
    except ValueError:
        return None


def pdf_text(content):
    try:
        document = PdfReader(io.BytesIO(content))
        if document.is_encrypted or len(document.pages) > 10:
            raise ValueError('암호가 없고 10쪽 이하인 PDF를 사용해 주세요.')
        text = '\n'.join(page.extract_text() or '' for page in document.pages).strip()
    except ValueError:
        raise
    except Exception as error:
        raise ValueError('PDF를 읽지 못했어요. 예약확인서 내용을 붙여넣어 주세요.') from error
    if not text:
        raise ValueError('PDF에서 텍스트를 찾지 못했어요. 내용을 붙여넣어 주세요.')
    return text[:12000]


class Store:
    def __init__(self, db_path):
        self.uri = False
        self.keeper = None
        self.path = self.writable_path(db_path)
        with self.connect() as connection:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.execute('PRAGMA busy_timeout=5000')
            connection.execute('''CREATE TABLE IF NOT EXISTS requests (
                traveler TEXT PRIMARY KEY, host TEXT UNIQUE NOT NULL, booking TEXT NOT NULL,
                demo INTEGER NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                reason TEXT NOT NULL DEFAULT '', replied_at TEXT,
                passport TEXT NOT NULL DEFAULT 'none'
            )''')
            columns = {row['name'] for row in connection.execute('PRAGMA table_info(requests)')}
            for column, default in {
                'property_email': '', 'traveler_email': '', 'delivery': 'manual', 'notification': 'none',
                'email_reply': '', 'precheckin_completed_at': '',
                'mail_ref': '', 'reply_precheckin_url': '',
                'delivery_sent_at': '', 'followup_delivery': 'none', 'followup_sent_at': '',
                'delivery_version': '0', 'notification_version': '0',
                'consented_at': '', 'consent_scope': '',
            }.items():
                if column not in columns:
                    connection.execute(f"ALTER TABLE requests ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
            if 'followup_version' not in columns:
                connection.execute("ALTER TABLE requests ADD COLUMN followup_version INTEGER NOT NULL DEFAULT 0")
            for row in connection.execute("SELECT traveler FROM requests WHERE mail_ref='' ").fetchall():
                connection.execute('UPDATE requests SET mail_ref=? WHERE traveler=?',
                                   (secrets.token_urlsafe(24), row['traveler']))
            connection.execute('''CREATE TABLE IF NOT EXISTS imported_reservations (
                dedupe TEXT PRIMARY KEY, booking TEXT NOT NULL, imported_at TEXT NOT NULL,
                traveler TEXT NOT NULL DEFAULT ''
            )''')
            imported_columns = {row['name'] for row in connection.execute('PRAGMA table_info(imported_reservations)')}
            if 'traveler' not in imported_columns:
                connection.execute("ALTER TABLE imported_reservations ADD COLUMN traveler TEXT NOT NULL DEFAULT ''")
            connection.execute('''CREATE TABLE IF NOT EXISTS import_issues (
                uid TEXT PRIMARY KEY, detected_at TEXT NOT NULL, reason TEXT NOT NULL
            )''')
            connection.execute('''CREATE TABLE IF NOT EXISTS judge_trials (
                token TEXT PRIMARY KEY, dedupe TEXT UNIQUE NOT NULL, traveler TEXT
            )''')
            judge_columns = {row['name'] for row in connection.execute('PRAGMA table_info(judge_trials)')}
            if 'consent_token' not in judge_columns:
                connection.execute("ALTER TABLE judge_trials ADD COLUMN consent_token TEXT NOT NULL DEFAULT ''")
            connection.execute('''CREATE TABLE IF NOT EXISTS booking_consents (
                consent_token TEXT PRIMARY KEY, property_name TEXT NOT NULL, guest TEXT NOT NULL,
                check_in TEXT NOT NULL, check_out TEXT NOT NULL, granted_at TEXT NOT NULL,
                expires_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'authorized',
                booking TEXT NOT NULL DEFAULT '', traveler TEXT NOT NULL DEFAULT '',
                traveler_email TEXT NOT NULL DEFAULT ''
            )''')
            consent_columns = {row['name'] for row in connection.execute('PRAGMA table_info(booking_consents)')}
            if 'traveler_email' not in consent_columns:
                connection.execute("ALTER TABLE booking_consents ADD COLUMN traveler_email TEXT NOT NULL DEFAULT ''")
            connection.execute('CREATE INDEX IF NOT EXISTS booking_consent_match ON booking_consents(status, check_in, check_out)')

    def writable_path(self, db_path):
        # 실행 사용자나 쓰기 권한이 다른 환경(빌더 등)에서도 시작되도록: 지정 경로 -> 임시 폴더 -> 메모리 순으로 쓴다.
        import tempfile
        candidates = [Path(db_path)]
        try:
            candidates.append(Path(tempfile.gettempdir()) / 'checkin.sqlite3')
        except OSError:
            pass
        for path in candidates:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                probe = sqlite3.connect(path, timeout=5)
                try:
                    probe.execute('CREATE TABLE IF NOT EXISTS write_probe (x)')
                    probe.commit()
                finally:
                    probe.close()
                return path
            except (OSError, sqlite3.Error):
                continue
        self.uri = True
        memory = 'file:checkin-judge?mode=memory&cache=shared'
        self.keeper = sqlite3.connect(memory, uri=True, check_same_thread=False)
        return memory

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5, uri=self.uri, check_same_thread=False)
        connection.execute('PRAGMA busy_timeout=5000')
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def create(self, booking, demo=False, delivery=None, consent_granted=False):
        delivery = delivery or Delivery()
        traveler, host = (secrets.token_urlsafe(24) for _ in range(2))
        state = 'demo_sent' if demo else 'queued' if delivery.property_email else 'manual'
        with self.connect() as connection:
            connection.execute('''INSERT INTO requests(traveler, host, mail_ref, booking, demo, created_at, property_email, traveler_email, delivery,
                               consented_at, consent_scope) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                               (traveler, host, secrets.token_urlsafe(24), booking.model_dump_json(), demo, now(),
                                delivery.property_email, delivery.traveler_email, state,
                                now() if consent_granted else '',
                                'booking_details_to_property_and_reply_tracking' if consent_granted else ''))
        return self.read(traveler, 'traveler')

    def import_reservation(self, dedupe, booking_json, property_email=''):
        parsed = json.loads(booking_json)
        booking = Reservation.model_validate({key: value for key, value in parsed.items()
                                             if key in Reservation.model_fields and value != ''})
        traveler = ''
        with self.connect() as connection:
            inserted = connection.execute('''INSERT OR IGNORE INTO imported_reservations(dedupe, booking, imported_at, traveler)
                VALUES (?, ?, ?, '')''', (dedupe, booking_json, now())).rowcount
            if not inserted:
                return False
            candidates = connection.execute('''SELECT * FROM booking_consents WHERE status='authorized'
                AND check_in=? AND check_out=? AND expires_at>? ORDER BY granted_at''',
                (booking.check_in.isoformat(), booking.check_out.isoformat() if booking.check_out else '', now())).fetchall()
            matches = [candidate for candidate in candidates
                       if match_key(candidate['property_name']) == match_key(booking.property_name) and
                       match_key(candidate['guest']) == match_key(booking.guest)]
            consent = matches[0] if len(matches) == 1 else None
            if len(matches) > 1:
                for candidate in matches:
                    connection.execute("UPDATE booking_consents SET status='ambiguous_match', booking=? WHERE consent_token=?",
                                       (booking.model_dump_json(), candidate['consent_token']))
            if consent:
                connection.execute("UPDATE booking_consents SET status='booking_received', booking=? WHERE consent_token=?",
                                   (booking.model_dump_json(), consent['consent_token']))
                if property_email:
                    delivery = Delivery(property_email=property_email, traveler_email=consent['traveler_email'])
                    traveler, host = (secrets.token_urlsafe(24) for _ in range(2))
                    connection.execute('''INSERT INTO requests(traveler, host, mail_ref, booking, demo, created_at, property_email, traveler_email,
                        delivery, consented_at, consent_scope) VALUES (?, ?, ?, ?, 0, ?, ?, ?, 'queued', ?, ?)''',
                        (traveler, host, secrets.token_urlsafe(24), booking.model_dump_json(), now(),
                         delivery.property_email, delivery.traveler_email, consent['granted_at'],
                         'booking_details_to_property_and_reply_tracking' +
                         ('|email_updates' if consent['traveler_email'] else '')))
                    connection.execute('UPDATE imported_reservations SET traveler=? WHERE dedupe=?', (traveler, dedupe))
                    connection.execute("UPDATE booking_consents SET status='consumed', traveler=? WHERE consent_token=?",
                                       (traveler, consent['consent_token']))
        return bool(inserted)

    def authorize_booking_monitoring(self, intent, consent_granted):
        if not consent_granted:
            raise PermissionError('예약 후 숙소 확인 추적에 동의하지 않았어요.')
        token = secrets.token_urlsafe(24)
        granted_at = now()
        expires_at = (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(timespec='seconds')
        with self.connect() as connection:
            connection.execute('''INSERT INTO booking_consents(consent_token, property_name, guest, check_in, check_out, granted_at, expires_at, traveler_email)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                (token, intent.property_name, intent.guest, intent.check_in.isoformat(), intent.check_out.isoformat(),
                 granted_at, expires_at, intent.traveler_email))
        return {'consent_token': token, 'granted_at': granted_at, 'expires_at': expires_at,
                'scope': 'booking_details_to_property_and_reply_tracking' +
                         ('|email_updates' if intent.traveler_email else '')}

    def booking_consent(self, token):
        with self.connect() as connection:
            row = connection.execute('SELECT * FROM booking_consents WHERE consent_token=?', (token,)).fetchone()
            if row and row['status'] == 'authorized' and row['expires_at'] <= now():
                connection.execute("UPDATE booking_consents SET status='expired' WHERE consent_token=?", (token,))
                row = connection.execute('SELECT * FROM booking_consents WHERE consent_token=?', (token,)).fetchone()
        if not row:
            raise LookupError('예약 안심 확인 동의를 찾을 수 없어요.')
        return dict(row)

    def register_judge_trial(self, trial_token, dedupe, consent_token, max_trials=100):
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if connection.execute('SELECT COUNT(*) FROM judge_trials').fetchone()[0] >= max_trials:
                raise PermissionError('심사용 체험 횟수 한도에 도달했어요.')
            connection.execute('INSERT INTO judge_trials(token, dedupe, consent_token) VALUES (?, ?, ?)',
                               (trial_token, dedupe, consent_token))

    def judge_trial_count(self):
        with self.connect() as connection:
            return connection.execute('SELECT COUNT(*) FROM judge_trials').fetchone()[0]

    def judge_trial(self, trial_token):
        with self.connect() as connection:
            row = connection.execute('''SELECT COALESCE(judge_trials.traveler, imported_reservations.traveler) AS traveler,
                imported_reservations.booking FROM judge_trials
                LEFT JOIN imported_reservations USING(dedupe) WHERE judge_trials.token=?''', (trial_token,)).fetchone()
        if not row:
            raise LookupError('심사용 체험을 먼저 시작해 주세요.')
        return dict(row)

    def imported_reservations(self):
        with self.connect() as connection:
            rows = connection.execute('''SELECT booking, traveler FROM imported_reservations
                                         ORDER BY imported_at DESC LIMIT 20''').fetchall()
        result = []
        for row in rows:
            booking = json.loads(row['booking'])
            traveler = row['traveler']
            automation = None
            if traveler:
                state = self.read(traveler, 'traveler')
                public_state = view(state, 'traveler')
                automation = {'status': public_state['status'], 'delivery': state['delivery'], 'traveler_token': traveler}
            result.append({'booking': booking, 'automation': automation})
        return result

    def record_import_issue(self, uid, reason):
        with self.connect() as connection:
            connection.execute('INSERT OR IGNORE INTO import_issues(uid, detected_at, reason) VALUES (?, ?, ?)',
                               (str(uid), now(), reason))
            connection.execute('''DELETE FROM import_issues WHERE uid NOT IN (
                SELECT uid FROM import_issues ORDER BY detected_at DESC LIMIT 100
            )''')

    def import_issues(self):
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(
                'SELECT detected_at, reason FROM import_issues ORDER BY detected_at DESC LIMIT 20')]

    def read(self, token, role):
        if role not in ('traveler', 'host'):
            raise ValueError('알 수 없는 접근 유형이에요.')
        with self.connect() as connection:
            row = connection.execute(f'SELECT * FROM requests WHERE {role} = ?', (token,)).fetchone()
        if not row:
            raise LookupError('요청을 찾을 수 없어요. 링크를 확인해 주세요.')
        return dict(row)

    def mailbox_requests(self, limit=50):
        limit = min(100, max(1, int(limit)))
        with self.connect() as connection:
            rows = connection.execute('''SELECT traveler, host, booking, created_at, status, reason, replied_at,
                property_email, traveler_email, delivery, notification, email_reply, delivery_sent_at,
                followup_delivery, followup_sent_at
                FROM requests WHERE demo=0 ORDER BY created_at DESC LIMIT ?''', (limit,)).fetchall()
        return [dict(row) for row in rows]

    def reply(self, token, status, reason, passport):
        row = self.read(token, 'host')
        if status != 'replied' and not reason.strip():
            raise ValueError('예약을 어떻게 확인했는지 근거를 입력해 주세요.')
        if status == 'confirmed' and not has_confirmation_evidence(row['booking'], reason):
            raise ValueError('예약 확인 완료로 등록하려면 예약번호와 입실 날짜를 답변에 적어 주세요.')
        if status != 'confirmed' or not Reservation.model_validate_json(row['booking']).international:
            passport = 'none'
        reply_only = status == 'replied'
        with self.connect() as connection:
            updated = connection.execute('''UPDATE requests SET status=?, reason=?, passport=?, replied_at=?,
                                          email_reply=?,
                                          notification=CASE WHEN traveler_email<>'' AND demo=0 THEN 'queued' ELSE 'none' END,
                                          notification_version=notification_version+1,
                                          reply_precheckin_url=CASE WHEN ?<>'' THEN ? ELSE reply_precheckin_url END
                                          WHERE host=? AND status='pending' AND (?=0 OR email_reply<>?)''',
                                         ('pending' if reply_only else status, reason, passport, now(),
                                          reason if reply_only else '', first_https_url(reason), first_https_url(reason),
                                          token, reply_only, reason)).rowcount
        if not updated:
            raise RuntimeError('이 요청에는 이미 답변이 등록됐어요.')
        return self.read(token, 'host')

    def claim_mail(self, column, traveler=None):
        if column not in ('delivery', 'notification', 'followup'):
            raise ValueError('지원하지 않는 발송 유형이에요.')
        with self.connect() as connection:
            if column == 'followup':
                after_hours = max(1, int(os.getenv('CHECKIN_REMINDER_AFTER_HOURS', '24')))
                cutoff = (datetime.now(timezone.utc) - timedelta(hours=after_hours)).isoformat(timespec='seconds')
                row = connection.execute('''UPDATE requests SET followup_delivery='sending', followup_version=followup_version+1
                    WHERE traveler=(SELECT traveler FROM requests WHERE demo=0 AND status='pending' AND delivery='sent'
                    AND replied_at IS NULL AND followup_delivery='none' AND delivery_sent_at<>'' AND delivery_sent_at<=?
                    AND (? IS NULL OR traveler=?) ORDER BY delivery_sent_at LIMIT 1)
                    AND followup_delivery='none' RETURNING *''', (cutoff, traveler, traveler)).fetchone()
                return dict(row) if row else None
            consent_filter = "AND (demo=1 OR consented_at<>'')" if column == 'delivery' else ''
            row = connection.execute(f'''UPDATE requests SET {column}='sending' WHERE traveler=(
                SELECT traveler FROM requests WHERE {column}='queued' {consent_filter}
                AND (? IS NULL OR traveler=?) ORDER BY created_at LIMIT 1
            ) AND {column}='queued' RETURNING *''', (traveler, traveler)).fetchone()
        return dict(row) if row else None

    def complete_mail(self, traveler, column, success, version=None):
        if column not in ('delivery', 'notification', 'followup'):
            raise ValueError('지원하지 않는 발송 유형이에요.')
        with self.connect() as connection:
            if column == 'followup':
                connection.execute('''UPDATE requests SET followup_delivery=?, followup_sent_at=?
                    WHERE traveler=? AND followup_delivery='sending' AND followup_version=?''',
                    ('sent' if success else 'unknown', now() if success else '', traveler, version))
                return
            version_column = f'{column}_version'
            sent_at = ", delivery_sent_at=CASE WHEN ? THEN ? ELSE delivery_sent_at END" if column == 'delivery' else ''
            if version is None:
                connection.execute(f"UPDATE requests SET {column}=?{sent_at} WHERE traveler=? AND {column}='sending'",
                                   ('sent' if success else 'unknown', *((success, now()) if column == 'delivery' else ()), traveler))
            else:
                connection.execute(f"UPDATE requests SET {column}=?{sent_at} WHERE traveler=? AND {column}='sending' AND {version_column}=?",
                                   ('sent' if success else 'unknown', *((success, now()) if column == 'delivery' else ()), traveler, version))

    def recover_interrupted_mail(self):
        with self.connect() as connection:
            connection.execute("UPDATE requests SET delivery='unknown' WHERE delivery='sending'")
            connection.execute("UPDATE requests SET notification='unknown' WHERE notification='sending'")
            connection.execute("UPDATE requests SET followup_delivery='unknown' WHERE followup_delivery='sending'")
            connection.execute("UPDATE requests SET delivery='manual' WHERE delivery='queued' AND demo=0 AND consented_at=''")

    def age_judge_trial_for_reminder(self, trial_token):
        after_hours = max(1, int(os.getenv('CHECKIN_REMINDER_AFTER_HOURS', '24')))
        sent_at = (datetime.now(timezone.utc) - timedelta(hours=after_hours + 1)).isoformat(timespec='seconds')
        with self.connect() as connection:
            row = connection.execute('''SELECT COALESCE(judge_trials.traveler, imported_reservations.traveler) AS traveler
                FROM judge_trials LEFT JOIN imported_reservations USING(dedupe) WHERE judge_trials.token=?''',
                (trial_token,)).fetchone()
            if not row or not row['traveler']:
                return False
            return bool(connection.execute('''UPDATE requests SET delivery_sent_at=? WHERE traveler=? AND demo=0
                AND status='pending' AND delivery='sent' AND followup_delivery='none' ''',
                (sent_at, row['traveler'])).rowcount)

    def record_email_reply(self, mail_ref, sender, status, message):
        with self.connect() as connection:
            current = connection.execute('''SELECT booking FROM requests WHERE mail_ref=? AND lower(property_email)=lower(?)
                AND demo=0 AND status='pending' AND delivery IN ('sending', 'sent', 'unknown')''',
                (mail_ref, sender)).fetchone()
            if not current:
                return False
            if status == 'confirmed' and not has_confirmation_evidence(current['booking'], message):
                status = 'pending'
            url = first_https_url(message)
            return bool(connection.execute('''UPDATE requests SET status=?, reason=?, email_reply=?, replied_at=?,
                notification=CASE WHEN traveler_email<>'' THEN 'queued' ELSE 'none' END,
                notification_version=notification_version+1,
                followup_delivery=CASE WHEN followup_delivery='none' THEN 'cancelled' ELSE followup_delivery END,
                reply_precheckin_url=CASE WHEN ?<>'' THEN ? ELSE reply_precheckin_url END
                WHERE mail_ref=? AND lower(property_email)=lower(?) AND demo=0 AND status='pending'
                AND delivery IN ('sending', 'sent', 'unknown') AND email_reply<>?''',
                (status, message, message, now(), url, url, mail_ref, sender, message)).rowcount)

    def passport_step(self, token, role):
        row = self.read(token, role)
        if role == 'traveler' and row['demo']:
            column, previous, next_status = 'traveler', 'online', 'submitted'
        elif role == 'host':
            column, previous, next_status = 'host', 'submitted' if row['demo'] else 'online', 'received'
        else:
            raise RuntimeError('숙소가 안내한 공식 채널에서 직접 제출해 주세요.')
        with self.connect() as connection:
            updated = connection.execute(f'''UPDATE requests SET passport=?
                                           WHERE {column}=? AND status='confirmed' AND passport=?''',
                                         (next_status, token, previous)).rowcount
        latest = self.read(token, role)
        if not updated and latest['passport'] not in (next_status, 'received'):
            raise RuntimeError('현재 상태에서 여권 접수 내역을 변경할 수 없어요.')
        return latest

    def complete_precheckin(self, token):
        row = self.read(token, 'traveler')
        booking = Reservation.model_validate_json(row['booking'])
        if not booking.precheckin_url and not row['reply_precheckin_url']:
            raise RuntimeError('예약에 숙소 사전 체크인 링크가 등록되어 있지 않아요.')
        with self.connect() as connection:
            connection.execute("UPDATE requests SET precheckin_completed_at=? WHERE traveler=? AND precheckin_completed_at=''",
                               (now(), token))
        return self.read(token, 'traveler')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def match_key(value):
    return re.sub(r'[^\w]', '', value.casefold(), flags=re.UNICODE)


def has_confirmation_evidence(booking_json, message):
    booking = Reservation.model_validate_json(booking_json)
    text = message.casefold()
    references = [value.casefold() for value in (booking.reference, booking.hotel_reference) if value]
    date_patterns = re.findall(r'\d{4}[-/.年]\s*\d{1,2}[-/.月]\s*\d{1,2}日?|\d{1,2}[./-]\d{1,2}[./-]\d{4}|[A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?[,]?\s+\d{4}', message)
    date_patterns.extend(re.findall(r'\d{4}년\s*\d{1,2}월\s*\d{1,2}일', message))
    dates = {read_date(value) for value in date_patterns}
    return any(reference in text for reference in references) and booking.check_in.isoformat() in dates


def request_message(booking, host_link):
    name = booking['guest']
    ref = booking['hotel_reference'] or booking['reference']
    check_in = booking['check_in']
    check_out = booking['check_out']
    arrival = booking['arrival']
    if booking['language'] == 'ja':
        message = f'こんにちは。以下の予約をご確認ください。\n予約番号：{ref}\n宿泊者：{name}\nチェックイン：{check_in}'
        if check_out:
            message += f'\nチェックアウト：{check_out}'
        if arrival:
            message += f'\n到着予定：{arrival}'
        message += '\n予約状況をご確認のうえ、ご返信をお願いいたします。'
        if booking['international']:
            message += '\n事前チェックインが可能な場合は、公式登録ページをご案内ください。'
    elif booking['language'] == 'en':
        message = f'Hello, please confirm the following reservation.\nReference: {ref}\nGuest: {name}\nCheck-in: {check_in}'
        if check_out:
            message += f'\nCheck-out: {check_out}'
        if arrival:
            message += f'\nArrival: {arrival}'
        message += '\nPlease reply once confirmed.'
        if booking['international']:
            message += '\nIf pre-check-in is available, please share the official registration page.'
    else:
        message = f'안녕하세요. 아래 예약 확인 부탁드립니다.\n예약번호: {ref}\n투숙객: {name}\n입실: {check_in}'
        if check_out:
            message += f'\n퇴실: {check_out}'
        if arrival:
            message += f'\n도착 예정: {arrival}'
        message += '\n예약 확인 후 회신 부탁드립니다.'
        if booking['international']:
            message += '\n사전 체크인이 가능하면 숙소 공식 등록 페이지를 안내해 주세요.'
    return f'{message}\n\n{host_link}'


def view(row, role, origin='', include_host_link=False, include_demo_host_link=True):
    booking = Reservation.model_validate_json(row['booking']).model_dump(mode='json')
    status = row['status']
    visible_status = 'replied' if status == 'pending' and row['email_reply'] else status
    result = {'booking': booking, 'status': visible_status, 'reason': row['reason'], 'reply_at': row['replied_at'],
              'passport': row['passport'], 'demo': bool(row['demo'])}
    result['confirmation'] = {
        'pending': '숙소의 예약 확인 답변을 기다리고 있어요.',
        'confirmed': '숙소가 예약을 확인했다고 답변했어요.',
        'missing': '숙소가 예약을 찾지 못했다고 답변했어요.',
        'unavailable': '숙소가 요청한 일정의 입실이 어렵다고 답변했어요.',
        'replied': '숙소에서 답변이 왔지만 예약 확인 여부는 아직 명확하지 않아요.',
    }[visible_status]
    if role == 'traveler':
        host_link = f"{origin}/host/{row['host']}"
        expose_host_link = include_host_link or (row['demo'] and include_demo_host_link)
        result.update(traveler_url=f"{origin}/check/{row['traveler']}", host_url=host_link if expose_host_link else None,
                      delivery=row['delivery'], notification=row['notification'],
                      followup_delivery=row.get('followup_delivery', 'none'),
                      followup_sent_at=row.get('followup_sent_at') or None,
                      property_email=row['property_email'],
                      request_message=request_message(booking, host_link if expose_host_link else ''))
        result['precheckin_completed_at'] = row.get('precheckin_completed_at') or None
        result['consented_at'] = row.get('consented_at') or None
        result['reply_precheckin_url'] = row.get('reply_precheckin_url') or None
        if result['reply_precheckin_url']:
            url_host = (urlsplit(result['reply_precheckin_url']).hostname or '').lower()
            email_host = row['property_email'].rsplit('@', 1)[-1].lower() if '@' in row['property_email'] else ''
            result['reply_precheckin_url_verified'] = bool(email_host and (url_host == email_host or url_host.endswith('.' + email_host)))
        result['delivery_explainer'] = {
            'demo_sent': '숙소 확인 요청을 보냈어요. 답변을 기다리고 있습니다.',
            'queued': '확인 요청 메일을 발송 대기열에 넣었어요.',
            'sending': '확인 요청 메일을 전송하고 있어요.',
            'sent': '메일 서버가 확인 요청 메일을 받아들였어요. 이것만으로 숙소가 예약을 확인한 것은 아니에요.',
            'unknown': '메일 서버의 최종 응답을 확인하지 못했어요. 중복 발송 전에 숙소에 도착했는지 확인해 주세요.',
            'manual': '아래 문구를 숙소 또는 예약 플랫폼 메시지에 직접 보내 주세요.',
        }.get(row['delivery'], '')
        if visible_status == 'pending':
            result['follow_up'] = request_message(booking, host_link if expose_host_link else '')
        if status in ('missing', 'unavailable'):
            report = '예약을 찾을 수 없다고' if status == 'missing' else '입실이 어렵다고'
            detail = f"\n숙소 답변: {row['reason']}" if row['reason'] else ''
            result['follow_up'] = (
                f"안녕하세요. {booking['property_name']}에 {booking['check_in']} 입실 예정인 {booking['guest']}입니다."
                f"\n예약번호는 {booking['reference']}입니다. 숙소가 {report} 답변했습니다.{detail}"
                '\n예약이 숙소에 전달됐는지 확인해 주시고, 이용이 어렵다면 대체 객실 또는 다른 해결 방법을 안내해 주세요.'
            )
    return result


def first_https_url(message):
    for candidate in re.findall(r'https://[^\s<>"\']+', message, re.I):
        candidate = candidate.rstrip('.,;:!?)]}，。；：！？」』】')
        try:
            parsed = urlsplit(candidate)
            if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password:
                return candidate[:2048]
        except ValueError:
            continue
    return ''
