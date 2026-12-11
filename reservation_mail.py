import hashlib
import json
import os
import re
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser

from booking import Delivery, Reservation, extract, read_date


class MailText(HTMLParser):
    boundaries = {'p', 'div', 'td', 'tr', 'li', 'br', 'h1', 'h2', 'h3', 'table'}

    def __init__(self):
        super().__init__()
        self.fragments = []
        self.skip_tags = set()

    def handle_starttag(self, tag, attrs):
        if tag in ('style', 'script', 'head'):
            self.skip_tags.add(tag)
        elif tag in self.boundaries and not self.skip_tags:
            self.fragments.append('\n')

    def handle_endtag(self, tag):
        if tag in self.skip_tags:
            self.skip_tags.remove(tag)
        elif tag in self.boundaries and not self.skip_tags:
            self.fragments.append('\n')

    def handle_data(self, data):
        if not self.skip_tags:
            self.fragments.append(data.replace('\n', ' '))


def reservation_from_text(text, subject=''):
    text = text.replace('\u200b', '').replace('\xa0', ' ')
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    lines = [line for line in lines if not re.match(r'(?i)^(?:pin\s*(?:번호|number|code)?|password|비밀번호)\s*[:：]', line)]
    fields = extract('\n'.join(lines))
    trip = re.search(r'(.{2,100}?)\s+숙박\s*\(\s*체크인\s*[:：]\s*([^;]+);\s*체크아웃\s*[:：]\s*([^)]+)\)', '\n'.join(lines))
    if trip:
        trip_check_in, trip_check_out = read_date(trip[2]), read_date(trip[3])
        fields.update(property_name=trip[1].strip())
        if trip_check_in:
            fields['check_in'] = trip_check_in
        if trip_check_out:
            fields['check_out'] = trip_check_out
    if not fields.get('property_name'):
        hotel = re.search(r'\[예약 확정 안내\]\s*(.+?)\s+예약이 확정되었습니다', subject)
        if hotel:
            fields['property_name'] = hotel[1]

    labels = {'guest': r'투숙객\s*이름|guest\s*name|宿泊者名', 'reference': r'예약\s*번호|booking\s*(?:number|reference)|予約番号',
              'check_in': r'체크\s*인|check[ -]?in|チェックイン', 'check_out': r'체크\s*아웃|check[ -]?out|チェックアウト'}
    for index, line in enumerate(lines):
        for field, label in labels.items():
            if fields.get(field):
                continue
            item = re.fullmatch(rf'(?:{label})\s*[:：]?\s*(.*)', line, re.I)
            if not item:
                continue
            candidate = item[1].strip() or next(iter(lines[index + 1:index + 2]), '')
            if field in ('check_in', 'check_out'):
                candidate = read_date(candidate)
            elif field == 'reference' and not re.fullmatch(r'[\w-]{4,80}', candidate):
                continue
            elif field == 'guest' and (not candidate or len(candidate) > 100 or any(char.isdigit() for char in candidate)):
                continue
            if candidate:
                fields[field] = candidate
    if re.search(r'일본|오사카|교토|도쿄|홋카이도|후쿠오카|JAPAN|JAPANESE', fields.get('property_name', '') + '\n' + '\n'.join(lines), re.I):
        fields.update(language='ja', international=True)
    return {key: value for key, value in fields.items() if value is not None}


def parse_reservation_email(raw):
    message = BytesParser(policy=policy.default).parsebytes(raw)
    subject = str(message.get('Subject', ''))
    part = message.get_body(preferencelist=('html', 'plain'))
    text = part.get_content() if part else ''
    if part and part.get_content_type() == 'text/html':
        parser = MailText()
        parser.feed(text)
        text = ''.join(parser.fragments)
    return reservation_from_text(text[:40000], subject)


def queue_reservation(store, raw):
    fields = parse_reservation_email(raw)
    booking = Reservation.model_validate({k: v for k, v in fields.items() if k in Reservation.model_fields and v != ''})
    origin = os.getenv('PUBLIC_BASE_URL', 'http://127.0.0.1:8765')
    outbound_transport_allowed = origin.startswith('https://') or os.getenv('CHECKIN_LOCAL_MAIL_TEST') == '1'
    auto_send = (outbound_transport_allowed and os.getenv('CHECKIN_AUTO_SEND_IMPORTED') == '1' and
                 all(os.getenv(key) for key in ('CHECKIN_SEND_TOKEN', 'CHECKIN_SMTP_HOST', 'CHECKIN_MAIL_FROM',
                                                'CHECKIN_IMAP_HOST', 'CHECKIN_IMAP_USER', 'CHECKIN_IMAP_PASSWORD',
                                                'CHECKIN_IMPORT_MAILBOX')))
    contact_json = os.getenv('CHECKIN_AUTO_PROPERTY_EMAILS', '{}')
    try:
        contacts = json.loads(contact_json)
    except json.JSONDecodeError as error:
        raise ValueError('숙소 자동 확인 연락처 설정이 올바른 JSON이 아니에요.') from error
    if not isinstance(contacts, dict):
        raise ValueError('숙소 자동 확인 연락처는 숙소명과 이메일 주소의 JSON 객체여야 해요.')
    property_email = ''
    if auto_send:
        property_email = next((value for name, value in contacts.items()
                               if isinstance(name, str) and name.strip().casefold() == booking.property_name.casefold()), '')
        if property_email:
            try:
                property_email = Delivery(property_email=property_email).property_email
            except ValueError:
                property_email = ''
    traveler_email = os.getenv('CHECKIN_AUTO_TRAVELER_EMAIL', '') if property_email else ''
    if traveler_email:
        try:
            traveler_email = Delivery(traveler_email=traveler_email).traveler_email
        except ValueError:
            traveler_email = ''
    store.import_reservation(booking_key(booking.property_name, booking.reference, booking.check_in),
                             json.dumps(fields, ensure_ascii=False), property_email, traveler_email)


def booking_key(property_name, reference, check_in):
    import_key = f'{property_name.casefold()}|{reference.casefold()}|{check_in}'
    return hashlib.sha256(import_key.encode()).hexdigest()
