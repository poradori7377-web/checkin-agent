const byId = id => document.getElementById(id);
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const fields = ['property_name', 'guest', 'reference', 'check_in', 'check_out', 'hotel_reference', 'arrival', 'language', 'international'];
const parts = location.pathname.split('/');
const role = parts[1] === 'host' ? 'host' : 'traveler';
const token = parts[2];
const endpoint = token ? `/api/${role}/${encodeURIComponent(token)}` : '';

let toastTimer;
let sampleMode = false;
let mailEnabled = false;
let importedBookings = [];
let lastState = '';
let mutating = false;

const messages = {
  ko: {
    host: '숙소 담당자', intro: '예약 시스템에서 확인한 뒤 여행객에게 결과를 알려주세요.',
    pending: '회신 대기', confirmed: '입실 확인 완료', missing: '예약을 찾을 수 없음', unavailable: '입실 어려움', replied: '숙소 회신 도착',
    guest: '투숙객', reference: '예약번호', date: '입실 날짜', arrival: '현지 도착 시각', unspecified: '미정',
    reply: '숙소 회신', outcome: '확인 결과', select: '결과를 선택해 주세요', note: '여행객에게 남길 메모 (선택)',
    passport: '여권 확인', none: '별도 안내 없음', onsite: '현장에서 여권 제시', online: '숙소 공식 채널에서 사전 제출',
    submitted: '가상 여권 제출됨', received: '여권 접수 완료', send: '회신 등록',
    receipt: '여권 접수 확인', demo: '가상 예약 시연', replyOnly: '메시지만 보내기',
  },
  en: {
    host: 'Property staff', intro: 'Check the reservation in your system and reply to the guest.',
    pending: 'Awaiting reply', confirmed: 'Check-in confirmed', missing: 'Reservation not found', unavailable: 'Check-in unavailable', replied: 'Reply received',
    guest: 'Guest', reference: 'Booking reference', date: 'Check-in date', arrival: 'Arrival (local time)', unspecified: 'Unspecified',
    reply: 'Property reply', outcome: 'Result', select: 'Select a result', note: 'Message to the guest (optional)',
    passport: 'Passport check', none: 'No instructions', onsite: 'Present passport at check-in', online: 'Submit through our official check-in channel',
    submitted: 'Sample passport submitted', received: 'Passport received', send: 'Send reply',
    receipt: 'Confirm passport receipt', demo: 'Demo reservation', replyOnly: 'Send a message only',
  },
  ja: {
    host: '宿泊施設の担当者', intro: '予約システムで確認し、宿泊者に結果をお知らせください。',
    pending: '回答待ち', confirmed: 'チェックイン可能', missing: '予約が見つからない', unavailable: 'チェックイン不可', replied: '回答を受信',
    guest: '宿泊者名', reference: '予約番号', date: 'チェックイン日', arrival: '到着時刻（現地時間）', unspecified: '未定',
    reply: '宿泊施設からの回答', outcome: '確認結果', select: '結果を選択してください', note: '宿泊者へのメモ（任意）',
    passport: 'パスポートの確認', none: '案内なし', onsite: '現地でパスポートを提示', online: '施設の公式窓口で事前提出',
    submitted: 'サンプルのパスポートを提出済み', received: 'パスポート受領済み', send: '回答を送信',
    receipt: 'パスポートの受領を確認', demo: 'デモ用の予約', replyOnly: 'メッセージのみ送信',
  },
};

function announce(message) {
  const toast = byId('toast');
  toast.textContent = message;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 5000);
}

async function api(url, options) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `요청 실패 (${response.status})`);
  return result;
}

function post(data) {
  return {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)};
}

async function act(button, action) {
  button.disabled = true;
  try { await action(); }
  catch (error) { announce(error.message); }
  finally { button.disabled = false; }
}

function applyBooking(booking) {
  for (const name of fields) {
    if (name === 'international') byId(name).checked = Boolean(booking[name]);
    else byId(name).value = booking[name] ?? '';
  }
  if (booking.property_email) byId('property-email').value = booking.property_email;
}

async function readConfirmation(body, contentType) {
  const result = await api('/api/parse', {method: 'POST', headers: {'Content-Type': contentType}, body});
  applyBooking(result.booking);
  announce('읽어온 예약 정보를 확인하고 빈 칸을 채워 주세요.');
}

function setupCreate() {
  byId('create-view').hidden = false;
  api('/api/capabilities').then(data => {
    mailEnabled = data.mail_enabled;
    byId('import-panel').hidden = !data.import_enabled;
    byId('mail-test-note').hidden = !data.mail_test;
    showMailFields();
  }).catch(error => announce(error.message));
  byId('confirmation').addEventListener('input', () => {
    sampleMode = false;
    showMailFields();
  });
  byId('load-sample').addEventListener('click', event => act(event.currentTarget, async () => {
    const data = await api('/api/sample');
    byId('confirmation').value = data.text;
    await readConfirmation(data.text, 'text/plain');
    sampleMode = true;
    showMailFields();
  }));
  byId('extract').addEventListener('click', event => act(event.currentTarget,
    () => readConfirmation(byId('confirmation').value, 'text/plain')));
  for (const [id, type] of [['pdf', 'application/pdf'], ['eml', 'message/rfc822']]) {
    byId(id).addEventListener('change', async event => {
      const input = event.currentTarget;
      const file = input.files[0];
      if (!file) return;
      sampleMode = false;
      showMailFields();
      await act(input, () => readConfirmation(file, type));
      input.value = '';
    });
  }
  byId('load-imports').addEventListener('click', event => act(event.currentTarget, async () => {
    const code = byId('import-token').value.trim();
    const response = await api('/api/imported', {headers: {Authorization: `Bearer ${code}`}});
    importedBookings = response.bookings;
    const select = byId('bookings-list');
    select.replaceChildren(new Option(importedBookings.length ? '예약을 선택해 주세요' : '가져온 예약이 없어요', ''));
    for (const [index, booking] of importedBookings.entries()) {
      select.add(new Option(`${booking.property_name} · ${booking.check_in}`, index));
    }
    if (mailEnabled) byId('send-token').value = code;
    if (importedBookings.length === 1) {
      select.value = '0';
      select.dispatchEvent(new Event('change'));
    }
  }));
  byId('bookings-list').addEventListener('change', event => {
    if (event.currentTarget.value === '') return;
    sampleMode = false;
    showMailFields();
    applyBooking(importedBookings[event.currentTarget.value]);
  });
  byId('booking-form').addEventListener('submit', event => {
    event.preventDefault();
    act(byId('create-request'), async () => {
      const booking = Object.fromEntries(fields.map(name => [name, name === 'international' ? byId(name).checked : byId(name).value]));
      booking.check_out ||= null;
      const demo = sampleMode && booking.reference === 'DEMO-KYOTO-2048';
      if (!demo && !mailEnabled) throw new Error('현재는 샘플로 메일을 보내볼 수 있어요. 위의 일본 숙소 샘플을 사용해 주세요.');
      const delivery = demo ? undefined : {property_email: byId('property-email').value.trim(), traveler_email: byId('traveler-email').value.trim()};
      if (!demo && !delivery.property_email) throw new Error('숙소 공식 이메일을 입력해 주세요.');
      const options = post({booking, demo, delivery});
      if (!demo) options.headers.Authorization = `Bearer ${byId('send-token').value.trim()}`;
      const result = await api('/api/requests', options);
      location.assign(result.traveler_url);
    });
  });
}

function showMailFields() {
  byId('mail-fields').hidden = sampleMode || !mailEnabled;
  byId('demo-note').hidden = !sampleMode;
  byId('mail-note').hidden = sampleMode || mailEnabled;
}

function fact(label, value) {
  return `<div><dt>${escape(label)}</dt><dd>${escape(value)}</dd></div>`;
}

function messageCard(title, id, message, action) {
  return `<section class="card compact"><h2>${title}</h2>
    <textarea readonly id="${id}" aria-label="${title}" rows="7">${escape(message)}</textarea>
    <div class="actions"><button type="button" data-copy="${id}">${action}</button></div></section>`;
}

function travelerActions(data) {
  if (data.status === 'pending' && data.delivery === 'demo_sent') {
    return `<section class="card compact"><h2>확인 메일 전송 완료</h2>
      <p>시연용 숙소 받은편지함에 확인 메일이 도착했어요. 숙소가 회신하면 이 화면에 바로 표시됩니다.</p>
      <details><summary>보낸 메일 보기</summary><p>${escape(data.request_message).replaceAll('\n', '<br>')}</p></details>
      <div class="actions"><a class="button primary" target="_blank" rel="noopener noreferrer" href="${escape(data.host_url)}">숙소 역할로 답변하기</a></div></section>`;
  }
  if (data.status === 'pending' && data.delivery === 'manual') {
    return `<section class="card compact"><h2>숙소에 확인 요청 보내기</h2>
      <p>아래 문구를 예약 플랫폼의 숙소 메시지나 기존 연락 채널에 붙여넣으세요.</p>
      <textarea readonly id="inquiry" aria-label="숙소 문의 문구" rows="5">${escape(data.request_message)}</textarea>
      <div class="actions">
        <button type="button" class="primary" data-copy="inquiry">보낼 문구 복사</button>
        <a class="button" target="_blank" rel="noopener noreferrer" href="${escape(data.host_url)}">${data.demo ? '숙소 역할로 답변하기' : '숙소 화면 열기'}</a>
      </div></section>`;
  }
  if (data.status === 'pending') {
    const status = {queued: '메일 발송 대기 중', sending: '숙소에 메일 보내는 중', sent: '확인 메일 전송 완료',
      unknown: '메일 발송 결과를 확인할 수 없어요'}[data.delivery];
    return `<section class="card compact"><h2>${status}</h2><p>${escape(data.property_email)}</p></section>`;
  }
  if (data.follow_up) return messageCard('예약 플랫폼에 보낼 문의', 'follow-up', data.follow_up, '문의 초안 복사');
  if (data.demo && (data.passport !== 'none' || data.status === 'replied')) {
    return `<section class="card compact"><a class="button" target="_blank" rel="noopener noreferrer" href="${escape(data.host_url)}">숙소 역할 화면 다시 열기</a></section>`;
  }
  return '';
}

function hostForm(data, strings) {
  if (!['pending', 'replied'].includes(data.status)) return '';
  return `<section class="card compact"><h2>${strings.reply}</h2><form class="staff-form" id="host-form">
    <div><label for="outcome">${strings.outcome}</label><select id="outcome" required>
      <option value="">${strings.select}</option><option value="confirmed">${strings.confirmed}</option>
      <option value="missing">${strings.missing}</option><option value="unavailable">${strings.unavailable}</option>
      <option value="replied">${strings.replyOnly}</option>
    </select></div>
    <div><label for="host-note">${strings.note}</label><textarea id="host-note" rows="2" maxlength="500"></textarea></div>
    ${data.booking.international ? `<div id="passport-choice" hidden><label for="host-passport">${strings.passport}</label>
      <select id="host-passport"><option value="none">${strings.none}</option><option value="onsite">${strings.onsite}</option>
      <option value="online">${strings.online}</option></select></div>` : ''}
    <button id="send-reply" class="primary" type="submit">${strings.send}</button></form></section>`;
}

function passportCard(data, strings) {
  if (data.passport === 'none') return '';
  const submit = role === 'traveler' && data.demo && data.passport === 'online';
  const receive = role === 'host' && (data.demo ? data.passport === 'submitted' : data.passport === 'online');
  return `<section class="card compact"><h2>${strings.passport}</h2>
    <p>${strings[data.passport]}</p>
    ${submit ? '<p>이 체험은 가상 자료로 제출 상태만 바꿉니다.</p><button type="button" class="primary" id="passport-step">가상 여권 제출</button>' : ''}
    ${receive ? `<button type="button" class="primary" id="passport-step">${strings.receipt}</button>` : ''}
  </section>`;
}

function render(data) {
  const stamp = JSON.stringify(data);
  if (lastState === stamp) return;
  lastState = stamp;
  const b = data.booking;
  const lang = role === 'host' ? b.language : 'ko';
  const strings = messages[lang];
  document.documentElement.lang = lang;
  if (role === 'host') byId('role-label').textContent = strings.host;
  const replyDate = data.reply_at && new Date(data.reply_at).toLocaleString(lang, {dateStyle: 'medium', timeStyle: 'short'});
  const awaitingSend = role === 'traveler' && data.status === 'pending' && ['queued', 'sending', 'unknown'].includes(data.delivery);
  const label = awaitingSend ? (data.delivery === 'unknown' ? '발송 결과 미확인' : '메일 전송 중') : strings[data.status];
  const intro = role === 'host' && data.status === 'pending' ? strings.intro
    : replyDate ? `${strings.reply} · ${escape(replyDate)}`
    : awaitingSend ? '숙소에 보낼 확인 메일의 전송 상태를 확인하고 있어요.' : '숙소 담당자의 회신을 기다리고 있어요.';
  byId('detail').innerHTML = `<section class="card">
    <span class="status ${data.status}" role="status">${label}</span>
    <h1>${escape(b.property_name)}</h1>
    <p class="intro">${intro}</p>
    ${data.demo ? `<p class="notice">${strings.demo}</p>` : ''}
    <dl class="facts">${fact(strings.guest, b.guest)}${fact(strings.reference, b.reference)}${fact(strings.date, b.check_in)}${fact(strings.arrival, b.arrival || strings.unspecified)}</dl>
    ${data.reason ? `<p class="notice">${escape(data.reason)}</p>` : ''}
    ${role === 'traveler' && data.notification === 'sent' ? '<p class="notice">회신 알림 이메일을 보냈어요.</p>' : ''}
  </section>${role === 'traveler' ? travelerActions(data) : hostForm(data, strings)}${passportCard(data, strings)}`;

  const outcome = byId('outcome');
  outcome?.addEventListener('change', () => {
    const passportChoice = byId('passport-choice');
    if (passportChoice) passportChoice.hidden = outcome.value !== 'confirmed';
    byId('host-note').required = outcome.value === 'replied';
  });
  byId('host-form')?.addEventListener('submit', event => {
    event.preventDefault();
    mutate(byId('send-reply'), `${endpoint}/reply`, post({status: outcome.value, reason: byId('host-note').value,
      passport: outcome.value === 'confirmed' ? (byId('host-passport')?.value ?? 'none') : 'none'}));
  });
  byId('passport-step')?.addEventListener('click', event => mutate(event.currentTarget, `${endpoint}/passport`, {method: 'POST'}));
}

async function mutate(button, url, options) {
  mutating = true;
  try { await act(button, async () => render(await api(url, options))); }
  finally { mutating = false; }
}

async function poll(first = false) {
  if (mutating) return;
  try {
    const data = await api(endpoint);
    if (!mutating) render(data);
  } catch (error) {
    if (first) byId('detail').innerHTML = `<section class="card"><h1>${escape(error.message)}</h1><a class="button" href="/">처음으로</a></section>`;
  }
}

byId('detail').addEventListener('click', async event => {
  const action = event.target.closest('[data-copy]');
  if (!action) return;
  const input = byId(action.dataset.copy);
  try {
    await navigator.clipboard.writeText(input.value);
    announce('문구를 복사했어요.');
  } catch {
    input.focus();
    input.select();
    announce('선택된 문구를 복사해 주세요.');
  }
});

if (token) {
  byId('detail-view').hidden = false;
  poll(true);
  setInterval(poll, 3200);
} else {
  setupCreate();
}
