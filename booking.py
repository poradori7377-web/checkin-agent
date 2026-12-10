import io
import json
import re
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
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


class Delivery(BaseModel):
    property_email: str = Field(default='', max_length=254, pattern=r'^(?:[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)?$')
    traveler_email: str = Field(default='', max_length=254, pattern=r'^(?:[A-Za-z0-9.!#$%&\x27*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)?$')


SAMPLE_TEXT = '''숙소: 하버 교토 호텔
투숙객: 김하늘
예약번호: DEMO-KYOTO-2048
체크인: {date}
도착 예정: 23:00
문의 언어: 일본어
해외 숙소: 예'''


def sample_text():
    today = datetime.now(timezone(timedelta(hours=9))).date()
    return SAMPLE_TEXT.format(date=today + timedelta(days=2))


FIELD_LABELS = {
    'property_name': r'숙소(?:명)?|호텔명|hotel(?: name)?|property(?: name)?|施設名|宿泊施設',
    'guest': r'투숙객(?:명)?|예약자(?:명)?|guest(?: name)?|宿泊者(?:名)?',
    'reference': r'예약\s*(?:번호|ID)|(?:booking|reservation)\s*(?:reference|number|ID|no\.?)|予約番号',
    'check_in': r'체크\s*인(?:\s*날짜)?|check[ -]?in(?: date)?|チェックイン(?:日)?',
    'check_out': r'체크\s*아웃(?:\s*날짜)?|check[ -]?out(?: date)?|チェックアウト(?:日)?',
    'hotel_reference': r'숙소\s*확정\s*번호|hotel confirmation (?:number|no\.?|reference)|宿泊施設確認番号',
    'arrival': r'도착\s*예정(?:\s*시각)?|arrival(?: time)?|到着予定(?:時刻)?',
    'language': r'문의\s*언어|language|言語',
    'international': r'해외\s*숙소|international',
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

    match = re.search(r'\b(\d{1,2}):(\d{2})\b', values.get('arrival', ''))
    values['arrival'] = f'{int(match[1]):02d}:{match[2]}' if match and int(match[1]) < 24 and int(match[2]) < 60 else ''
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
    match = re.search(r'(\d{4})\D{1,3}(\d{1,2})\D{1,3}(\d{1,2})(?!\d)', value)
    if match:
        try:
            return date(*(int(part) for part in match.groups())).isoformat()
        except ValueError:
            return None
    return None


def pdf_text(content):
    try:
        document = PdfReader(io.BytesIO(content))
        if document.is_encrypted or len(document.pages) > 10:
            raise ValueError('암호가 없고 10쪽 이하인 PDF를 사용해 주세요.')
        text = '\n'.join(page.extract_text() for page in document.pages).strip()
    except ValueError:
        raise
    except Exception as error:
        raise ValueError('PDF를 읽지 못했어요. 예약확인서 내용을 붙여넣어 주세요.') from error
    if not text:
        raise ValueError('PDF에서 텍스트를 찾지 못했어요. 내용을 붙여넣어 주세요.')
    return text[:12000]


class Store:
    def __init__(self, db_path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            connection.execute('''CREATE TABLE IF NOT EXISTS requests (
                traveler TEXT PRIMARY KEY, host TEXT UNIQUE NOT NULL, booking TEXT NOT NULL,
                demo INTEGER NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
                reason TEXT NOT NULL DEFAULT '', replied_at TEXT,
                passport TEXT NOT NULL DEFAULT 'none'
            )''')
            columns = {row['name'] for row in connection.execute('PRAGMA table_info(requests)')}
            for column, default in {
                'property_email': '', 'traveler_email': '', 'delivery': 'manual', 'notification': 'none',
                'email_reply': '',
            }.items():
                if column not in columns:
                    connection.execute(f"ALTER TABLE requests ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'")
            connection.execute('''CREATE TABLE IF NOT EXISTS imported_reservations (
                dedupe TEXT PRIMARY KEY, booking TEXT NOT NULL, imported_at TEXT NOT NULL
            )''')
            connection.execute('''CREATE TABLE IF NOT EXISTS judge_trials (
                token TEXT PRIMARY KEY, dedupe TEXT UNIQUE NOT NULL, traveler TEXT
            )''')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def create(self, booking, demo=False, delivery=None):
        delivery = delivery or Delivery()
        traveler, host = (secrets.token_urlsafe(24) for _ in range(2))
        state = 'demo_sent' if demo else 'queued' if delivery.property_email else 'manual'
        with self.connect() as connection:
            connection.execute('''INSERT INTO requests(traveler, host, booking, demo, created_at, property_email, traveler_email, delivery)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?)''', (traveler, host, booking.model_dump_json(), demo,
                               now(), delivery.property_email, delivery.traveler_email, state))
        return self.read(traveler, 'traveler')

    def import_reservation(self, dedupe, booking_json):
        with self.connect() as connection:
            connection.execute('INSERT OR IGNORE INTO imported_reservations VALUES (?, ?, ?)',
                               (dedupe, booking_json, now()))

    def register_judge_trial(self, trial_token, dedupe):
        with self.connect() as connection:
            connection.execute('INSERT INTO judge_trials(token, dedupe) VALUES (?, ?)', (trial_token, dedupe))

    def judge_trial(self, trial_token):
        with self.connect() as connection:
            row = connection.execute('''SELECT judge_trials.traveler, imported_reservations.booking FROM judge_trials
                LEFT JOIN imported_reservations USING(dedupe) WHERE judge_trials.token=?''', (trial_token,)).fetchone()
        if not row:
            raise LookupError('심사용 체험을 먼저 시작해 주세요.')
        return dict(row)

    def dispatch_judge_trial(self, trial_token):
        trial = self.judge_trial(trial_token)
        if trial['traveler']:
            return self.read(trial['traveler'], 'traveler')
        if not trial['booking']:
            raise ValueError('테스트 예약 메일을 읽는 중이에요. 잠시 뒤 예약 정보부터 확인해 주세요.')
        booking = json.loads(trial['booking'])
        reservation = Reservation.model_validate({key: value for key, value in booking.items() if key in Reservation.model_fields})
        traveler, host = (secrets.token_urlsafe(24) for _ in range(2))
        with self.connect() as connection:
            updated = connection.execute('UPDATE judge_trials SET traveler=? WHERE token=? AND traveler IS NULL',
                                         (traveler, trial_token)).rowcount
            if updated:
                connection.execute('''INSERT INTO requests(traveler, host, booking, demo, created_at, property_email, traveler_email, delivery)
                    VALUES (?, ?, ?, 0, ?, 'hotel@checkin.test', 'guest@checkin.test', 'queued')''',
                    (traveler, host, reservation.model_dump_json(), now()))
        return self.read(self.judge_trial(trial_token)['traveler'], 'traveler')

    def imported_reservations(self):
        with self.connect() as connection:
            return [dict(row) for row in connection.execute('''SELECT booking FROM imported_reservations
                                                              ORDER BY imported_at DESC LIMIT 20''')]

    def read(self, token, role):
        if role not in ('traveler', 'host'):
            raise ValueError('알 수 없는 접근 유형이에요.')
        with self.connect() as connection:
            row = connection.execute(f'SELECT * FROM requests WHERE {role} = ?', (token,)).fetchone()
        if not row:
            raise LookupError('요청을 찾을 수 없어요. 링크를 확인해 주세요.')
        return dict(row)

    def reply(self, token, status, reason, passport):
        row = self.read(token, 'host')
        if status != 'confirmed' or not Reservation.model_validate_json(row['booking']).international:
            passport = 'none'
        reply_only = status == 'replied'
        with self.connect() as connection:
            updated = connection.execute('''UPDATE requests SET status=?, reason=?, passport=?, replied_at=?,
                                          email_reply=?,
                                          notification=CASE WHEN traveler_email<>'' AND demo=0 THEN 'queued' ELSE 'none' END
                                          WHERE host=? AND status='pending' AND (?=0 OR email_reply<>?)''',
                                         ('pending' if reply_only else status, reason, passport, now(),
                                          reason if reply_only else '', token, reply_only, reason)).rowcount
        if not updated:
            raise RuntimeError('이 요청에는 이미 답변이 등록됐어요.')
        return self.read(token, 'host')

    def claim_mail(self, column):
        if column not in ('delivery', 'notification'):
            raise ValueError('지원하지 않는 발송 유형이에요.')
        with self.connect() as connection:
            row = connection.execute(f'''UPDATE requests SET {column}='sending' WHERE traveler=(
                SELECT traveler FROM requests WHERE {column}='queued' ORDER BY created_at LIMIT 1
            ) RETURNING *''').fetchone()
        return dict(row) if row else None

    def complete_mail(self, traveler, column, success):
        if column not in ('delivery', 'notification'):
            raise ValueError('지원하지 않는 발송 유형이에요.')
        with self.connect() as connection:
            connection.execute(f"UPDATE requests SET {column}=? WHERE traveler=? AND {column}='sending'",
                               ('sent' if success else 'unknown', traveler))

    def recover_interrupted_mail(self):
        with self.connect() as connection:
            connection.execute("UPDATE requests SET delivery='unknown' WHERE delivery='sending'")
            connection.execute("UPDATE requests SET notification='unknown' WHERE notification='sending'")

    def record_email_reply(self, host, sender, status, message):
        with self.connect() as connection:
            return bool(connection.execute('''UPDATE requests SET status=?, reason=?, email_reply=?, replied_at=?,
                notification=CASE WHEN traveler_email<>'' THEN 'queued' ELSE 'none' END
                WHERE host=? AND lower(property_email)=lower(?) AND demo=0 AND status='pending'
                AND delivery IN ('sending', 'sent', 'unknown') AND email_reply<>?''',
                (status, message, message, now(), host, sender, message)).rowcount)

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


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def request_message(booking, host_link):
    name = booking['guest']
    ref = booking['hotel_reference'] or booking['reference']
    check_in = booking['check_in']
    check_out = booking['check_out']
    arrival = booking['arrival']
    if booking['language'] == 'ja':
        message = f'こんにちは。{check_in}の予約（{name}、予約番号 {ref}）が登録されているかご確認いただけますか。'
        if check_out:
            message += f'チェックアウトは{check_out}です。'
        if arrival:
            message += f'現地時間{arrival}頃にチェックインできますか。'
        if booking['international']:
            message += '\nパスポートの提示が必要な場合は、提出方法も教えてください。'
    elif booking['language'] == 'en':
        message = f'Hello, could you confirm the reservation for {name} on {check_in} (reference: {ref})?'
        if check_out:
            message += f' Check-out is on {check_out}.'
        if arrival:
            message += f' Can I check in at around {arrival} local time?'
        if booking['international']:
            message += '\nIf a passport is required, could you confirm how I should provide it?'
    else:
        message = f'안녕하세요. {check_in} 입실 예정인 {name}입니다. 예약번호 {ref}가 숙소에 접수됐는지 확인 부탁드립니다.'
        if check_out:
            message += f' 퇴실일은 {check_out}입니다.'
        if arrival:
            message += f' 현지 시각 {arrival}쯤 입실 가능한지도 알려주세요.'
        if booking['international']:
            message += '\n여권 제시가 필요한 경우 제출 방법도 알려주세요.'
    return f'{message}\n\n{host_link}'


def view(row, role, origin=''):
    booking = Reservation.model_validate_json(row['booking']).model_dump(mode='json')
    status = row['status']
    visible_status = 'replied' if status == 'pending' and row['email_reply'] else status
    result = {'booking': booking, 'status': visible_status, 'reason': row['reason'], 'reply_at': row['replied_at'],
              'passport': row['passport'], 'demo': bool(row['demo'])}
    if role == 'traveler':
        host_link = f"{origin}/host/{row['host']}"
        result.update(traveler_url=f"{origin}/check/{row['traveler']}", host_url=host_link,
                      delivery=row['delivery'], notification=row['notification'],
                      property_email=row['property_email'],
                      request_message=request_message(booking, host_link))
        if visible_status == 'pending':
            result['follow_up'] = request_message(booking, host_link)
        if status in ('missing', 'unavailable'):
            report = '예약을 찾을 수 없다고' if status == 'missing' else '입실이 어렵다고'
            detail = f"\n숙소 답변: {row['reason']}" if row['reason'] else ''
            result['follow_up'] = (
                f"안녕하세요. {booking['property_name']}에 {booking['check_in']} 입실 예정인 {booking['guest']}입니다."
                f"\n예약번호는 {booking['reference']}입니다. 숙소가 {report} 답변했습니다.{detail}"
                '\n예약이 숙소에 전달됐는지 확인해 주시고, 이용이 어렵다면 대체 객실 또는 다른 해결 방법을 안내해 주세요.'
            )
    return result
