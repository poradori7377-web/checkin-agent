const byId = id => document.getElementById(id);
const escape = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
}[char]));
const fields = ['property_name', 'guest', 'reference', 'check_in', 'check_out', 'hotel_reference', 'arrival', 'language', 'international', 'precheckin_url'];
const parts = location.pathname.split('/');
const role = parts[1] === 'host' ? 'host' : 'traveler';
const token = parts[2];
const endpoint = token ? `/api/${role}/${encodeURIComponent(token)}` : '';

let toastTimer;
let sampleMode = false;
let mailEnabled = false;
let selectedAutoImport = false;
let importedBookings = [];
let lastState = '';
let mutating = false;

const messages = {
  ko: {
    host: '숙소 담당자', intro: '예약번호·투숙객명·입실 날짜를 예약 시스템과 대조한 뒤 확인 결과를 남겨주세요.',
    pending: '예약 확인 전 · 답변 대기', confirmed: '숙소 예약 확인 완료', missing: '숙소에서 예약을 찾지 못함', unavailable: '입실 어려움', replied: '답변 도착 · 확인 미완료',
    guest: '투숙객', reference: '예약번호', date: '입실 날짜', checkOut: '퇴실 날짜', hotelReference: '숙소 확인번호', arrival: '현지 도착 시각', unspecified: '미정',
    replyEvidence: '숙소 답변 내용', replyAt: '회신 시각',
    reply: '숙소 확인 결과 등록', outcome: '예약 확인 결과', select: '확인 결과를 선택해 주세요', note: '확인 근거 또는 여행객에게 전할 내용',
    hint: '예약번호·투숙객명·입실 날짜를 예약 시스템과 대조한 뒤 확인 결과를 남겨주세요. 일반 안내만 할 경우 “메시지만 보내기”를 선택하세요.',
    evidenceRequired: '확인 결과에는 필수', evidenceHelp: '예약번호와 입실 날짜 등 실제로 확인한 내용을 적어 주세요.',
    confirmedHint: '예: 예약번호 {reference}, 입실일 {date}가 확인되었습니다.', missingHint: '예: 해당 예약번호로 조회했으나 예약이 확인되지 않았습니다.',
    unavailableHint: '예: 예약은 확인했으나 요청한 시간에 입실이 어렵습니다.', replyHint: '숙소에서 받은 답변 내용을 입력해 주세요.',
    stepLabel: '예약 확인 진행 단계', stepBooking: '예약 정보 준비', stepRequest: '숙소에 확인 요청', stepReply: '숙소 답변 도착', stepResult: '확인 결과 안내',
    passport: '여권 확인', none: '별도 안내 없음', onsite: '현장에서 여권 제시', online: '숙소 공식 채널에서 사전 제출',
    submitted: '여권 정보 제출됨', received: '여권 접수 완료', send: '회신 등록',
    receipt: '여권 접수 확인', demo: '예약 확인', replyOnly: '메시지만 보내기',
  },
  en: {
    host: 'Property staff', intro: 'Match the booking reference, guest name, and check-in date in your system before replying.',
    pending: 'Awaiting reservation confirmation', confirmed: 'Reservation confirmed by property', missing: 'Property could not find reservation', unavailable: 'Check-in unavailable', replied: 'Reply received · confirmation pending',
    guest: 'Guest', reference: 'Booking reference', date: 'Check-in date', checkOut: 'Check-out date', hotelReference: 'Property confirmation number', arrival: 'Arrival (local time)', unspecified: 'Unspecified',
    replyEvidence: 'Property reply', replyAt: 'Reply received',
    reply: 'Record reservation check', outcome: 'Reservation check result', select: 'Select a result', note: 'Evidence or details for the guest',
    hint: 'Match the booking reference, guest name, and check-in date in your system before replying. Choose “Send a message only” for a general response.',
    evidenceRequired: 'required for a result', evidenceHelp: 'Add the booking reference and check-in date you actually checked.',
    confirmedHint: 'Example: We confirmed reference {reference} for check-in on {date}.', missingHint: 'Example: We could not find a reservation under this booking reference.',
    unavailableHint: 'Example: The reservation is confirmed, but check-in at the requested time is unavailable.', replyHint: 'Enter the message from the property.',
    stepLabel: 'Reservation confirmation progress', stepBooking: 'Booking details ready', stepRequest: 'Confirmation requested', stepReply: 'Property replied', stepResult: 'Result shared',
    passport: 'Passport check', none: 'No instructions', onsite: 'Present passport at check-in', online: 'Submit through our official check-in channel',
    submitted: 'Sample passport submitted', received: 'Passport received', send: 'Send reply',
    receipt: 'Confirm passport receipt', demo: 'Demo reservation', replyOnly: 'Send a message only',
  },
  ja: {
    host: '宿泊施設の担当者', intro: '予約番号・宿泊者名・チェックイン日を予約システムで照合してから回答してください。',
    pending: '予約確認の回答待ち', confirmed: '宿泊施設が予約を確認', missing: '宿泊施設で予約を確認できず', unavailable: 'チェックイン不可', replied: '回答あり・確認未完了',
    guest: '宿泊者名', reference: '予約番号', date: 'チェックイン日', checkOut: 'チェックアウト日', hotelReference: '施設確認番号', arrival: '到着時刻（現地時間）', unspecified: '未定',
    replyEvidence: '施設からの回答', replyAt: '回答日時',
    reply: '予約確認結果を登録', outcome: '予約確認結果', select: '確認結果を選択してください', note: '確認した内容・宿泊者への説明',
    hint: '予約番号・宿泊者名・チェックイン日を予約システムで照合してから回答してください。一般的な案内は「メッセージのみ送信」を選択します。',
    evidenceRequired: '確認結果の場合は必須', evidenceHelp: '実際に照合した予約番号やチェックイン日を記入してください。',
    confirmedHint: '例：予約番号{reference}、チェックイン日{date}を確認しました。', missingHint: '例：この予約番号では予約を確認できませんでした。',
    unavailableHint: '例：予約は確認できましたが、ご希望の時間のチェックインはできません。', replyHint: '施設からの回答内容を入力してください。',
    stepLabel: '予約確認の進捗', stepBooking: '予約情報を準備', stepRequest: '確認を依頼', stepReply: '施設から回答', stepResult: '確認結果を案内',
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
  const result = (response.headers.get('content-type') || '').includes('application/json')
    ? await response.json() : {error: `요청 실패 (${response.status})`};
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
  byId('property-email').value = booking.property_email ?? '';
}

async function refreshImports() {
  const code = byId('import-token').value.trim();
  if (!code) return;
  if (mailEnabled) byId('send-token').value = code;
  const previousItems = importedBookings;
  const selected = byId('bookings-list').value;
  const previous = previousItems[Number(selected)]?.booking;
  const response = await api('/api/imported', {headers: {Authorization: `Bearer ${code}`}});
  importedBookings = response.bookings;
  const select = byId('bookings-list');
  select.replaceChildren(new Option(importedBookings.length ? '예약을 선택해 주세요' : '가져온 예약이 없어요', ''));
  const autoResults = byId('auto-results');
  autoResults.innerHTML = importedBookings.filter(item => item.automation).map(item => {
    const booking = item.booking;
    const state = item.automation;
    const delivery = {queued: '확인 요청 발송 대기', sending: '확인 요청 전송 중', sent: '요청 전송 완료 · 숙소 답변 대기', unknown: '발송 결과 확인 필요'}[state.delivery] || '상태 확인 중';
    const confirmation = {confirmed: '숙소 예약 확인 완료', missing: '숙소에서 예약을 찾지 못함', unavailable: '입실 어려움', replied: '답변 도착 · 확인 미완료', pending: '숙소 예약 확인 답변 대기'}[state.status] || '';
    return `<article class="auto-item"><strong>${escape(booking.property_name)} · ${escape(booking.check_in)}</strong><p>${delivery}${confirmation ? ` · ${confirmation}` : ''}</p><a href="${escape(state.traveler_url)}">상세 상태 보기</a></article>`;
  }).join('');
  const issues = response.issues || [];
  byId('import-issues').innerHTML = issues.length
    ? `<section class="import-issue"><strong>자동 확인이 필요한 예약 메일 ${issues.length}건</strong><ul>${issues.map(issue =>
      `<li>${escape(issue.reason)} <small>${escape(new Date(issue.detected_at).toLocaleString())}</small></li>`).join('')}</ul><p>예약확인서를 .eml 파일로 직접 불러와 확인해 주세요.</p></section>`
    : '';
  for (const [index, item] of importedBookings.entries()) {
    const booking = item.booking;
    const suffix = item.automation ? ' · 자동 요청 등록됨' : ' · 동의 확인 후 처리';
    select.add(new Option(`${booking.property_name} · ${booking.check_in}${suffix}`, index));
  }
  if (previous) {
    const index = importedBookings.findIndex(item => item.booking.property_name === previous.property_name &&
      item.booking.reference === previous.reference && item.booking.check_in === previous.check_in);
    if (index >= 0) select.value = String(index);
  }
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
    if (data.import_enabled) {
      byId('import-help').textContent = '예약확인 메일을 가져와 내용을 정리합니다. 구매 시 체크인 안심비서 사용에 동의한 기록이 확인되지 않은 예약은 메일을 보내지 않으며, 에이전트에서 동의 상태를 확인해야 합니다.';
    }
    showMailFields();
  }).catch(error => announce(error.message));
  byId('confirmation').addEventListener('input', () => {
    sampleMode = false;
    showMailFields();
  });
  byId('one-touch-demo').addEventListener('click', event => act(event.currentTarget, async () => {
    if (!byId('one-touch-consent').checked) throw new Error('먼저 예약 정보 전송과 회신 추적에 동의해 주세요.');
    const stages = ['구매 동의를 기록했어요.', '예약 정보를 확인했어요.', '숙소에 확인 요청을 보냈어요.',
      '답변이 없어 다시 요청했어요.', '숙소 답변을 받았어요.'];
    byId('create-view').hidden = true;
    byId('detail-view').hidden = false;
    for (let index = 0; index < stages.length; index++) {
      byId('detail').innerHTML = `<section class="card"><span class="status pending">예약 확인 진행 중</span><h1>체크인 안심비서</h1><p class="intro">예약 확인 요청과 숙소 회신 안내를 처리하고 있어요.</p><div class="automation-summary"><strong>진행 상황</strong><ol>${stages.map((stage, item) => `<li>${item < index ? '✓ ' : item === index ? '진행 중 · ' : '대기 · '}${stage}</li>`).join('')}</ol></div></section>`;
      await new Promise(resolve => setTimeout(resolve, 850));
    }
    const now = new Date();
    const dateAt = offset => {
      const value = new Date(now);
      value.setDate(value.getDate() + offset);
      return `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`;
    };
    const checkIn = dateAt(2);
    const data = {
      booking: {property_name: '하버 교토 호텔', guest: '김하늘', reference: 'KYOTO-2048',
        check_in: checkIn, check_out: dateAt(5), hotel_reference: 'KYOTO-2048', arrival: '23:00',
        language: 'ja', international: true, precheckin_url: ''},
      status: 'replied', reason: '확인했습니다',
      reply_at: now.toISOString(), passport: 'none', demo: true, one_touch_demo: true,
      traveler_url: '', host_url: '', request_message: '', follow_up: null, delivery: 'demo_sent',
      followup_delivery: 'sent', followup_sent_at: new Date(now.getTime() - 12 * 60 * 60 * 1000).toISOString(),
      notification: 'none', property_email: '', reply_precheckin_url: null,
      precheckin_completed_at: null, confirmation: '숙소 답변이 도착했어요. 예약 확인 여부는 추가 확인이 필요합니다.',
      delivery_explainer: '숙소 확인 요청을 보내고 답변을 받았어요.', consented_at: now.toISOString(),
    };
    byId('create-view').hidden = true;
    byId('detail-view').hidden = false;
    lastState = '';
    render(data);
  }));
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
    await refreshImports();
    if (mailEnabled) byId('send-token').value = code;
    if (importedBookings.length === 1 && !importedBookings[0].automation) {
      const select = byId('bookings-list');
      select.value = '0';
      select.dispatchEvent(new Event('change'));
    }
  }));
  byId('import-token').addEventListener('blur', event => {
    if (event.currentTarget.value.trim()) act(byId('load-imports'), refreshImports);
  });
  setInterval(() => {
    if (!byId('import-panel').hidden && byId('import-token').value.trim()) refreshImports().catch(() => {});
  }, 15000);
  byId('bookings-list').addEventListener('change', event => {
    if (event.currentTarget.value === '') return;
    sampleMode = false;
    showMailFields();
    const item = importedBookings[event.currentTarget.value];
    selectedAutoImport = Boolean(item.automation);
    applyBooking(item.booking);
    if (selectedAutoImport) announce('이 예약은 자동 확인 요청이 이미 등록되어 있어요. 위의 상태 링크에서 진행 상황을 확인해 주세요.');
  });
  byId('booking-form').addEventListener('input', () => { selectedAutoImport = false; });
  byId('booking-form').addEventListener('submit', event => {
    event.preventDefault();
    act(byId('create-request'), async () => {
      if (selectedAutoImport) throw new Error('자동 등록된 예약은 새 요청을 보내지 않아요. 먼저 상태 링크를 확인해 주세요.');
      const booking = Object.fromEntries(fields.map(name => [name, name === 'international' ? byId(name).checked : byId(name).value.trim()]));
      booking.check_out ||= null;
      const demo = sampleMode && booking.reference === 'KYOTO-2048';
      const consentGranted = demo || byId('consent').checked;
      if (!demo && !consentGranted) throw new Error('예약 시 체크인 안심비서 사용에 동의한 예약만 처리할 수 있어요.');
      const summary = `${booking.property_name}\n투숙객: ${booking.guest}\n예약번호: ${booking.reference}\n입실일: ${booking.check_in}${booking.check_out ? `\n퇴실일: ${booking.check_out}` : ''}\n받는 곳: ${demo ? booking.property_name : byId('property-email').value.trim() || '숙소 이메일 입력 필요'}${booking.precheckin_url ? `\n사전 체크인 링크: ${new URL(booking.precheckin_url).hostname}` : ''}`;
      if (!window.confirm(`아래 예약 정보로 숙소 확인 요청을 보낼까요?\n\n${summary}\n\n메일 전송은 숙소가 예약을 확인했다는 뜻이 아닙니다.`)) return;
      if (!demo && !mailEnabled) throw new Error('메일 계정 연결을 완료한 뒤 다시 시도해 주세요.');
      const delivery = demo ? undefined : {property_email: byId('property-email').value.trim(), traveler_email: byId('traveler-email').value.trim()};
      if (!demo && !delivery.property_email) throw new Error('숙소 공식 이메일을 입력해 주세요.');
      const options = post({booking, demo, delivery, consent_granted: consentGranted});
      if (!demo) options.headers.Authorization = `Bearer ${byId('send-token').value.trim()}`;
      const result = await api('/api/requests', options);
      location.assign(result.traveler_url);
    });
  });
}

function showMailFields() {
  byId('mail-fields').hidden = sampleMode || !mailEnabled;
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
  const precheckinUrl = data.booking.precheckin_url || data.reply_precheckin_url;
  const precheckinVerified = !data.reply_precheckin_url || data.reply_precheckin_url_verified;
  const precheckin = precheckinUrl ? `<section class="card compact"><h2>숙소 사전 체크인</h2>
    ${data.precheckin_completed_at ? `<p class="notice">여행객이 사전 등록 완료로 표시했어요 · ${escape(new Date(data.precheckin_completed_at).toLocaleString())}</p>` : '<p>숙소 공식 페이지에서 직접 등록하세요. 여권 정보는 이 앱을 거치지 않습니다.</p>'}
    ${data.reply_precheckin_url ? `<p class="notice">숙소 이메일에서 받은 링크 · ${precheckinVerified ? '발신 이메일 도메인과 링크 도메인이 일치해요.' : '링크 도메인을 숙소 공식 안내와 대조하세요.'}</p>` : ''}
    <p class="recipient">주소 도메인 · ${escape(new URL(precheckinUrl).hostname)}</p>
    <div class="actions"><button type="button" class="primary" id="precheckin-open" data-url="${escape(precheckinUrl)}">링크 도메인 확인 후 열기</button>
    ${data.precheckin_completed_at ? '' : '<button type="button" id="precheckin-complete">사전 등록 완료 표시</button>'}</div>
    <small>등록 완료 표시는 여행객의 확인이며, 숙소 시스템에서 검증된 상태는 아닙니다. 페이지 주소의 도메인이 숙소 공식 안내와 일치하는지 먼저 확인하세요.</small></section>` : '';
  if (data.status === 'pending' && data.delivery === 'demo_sent') {
    return `<section class="card compact"><h2>숙소 확인 요청을 보냈어요</h2>
      <p>숙소의 답변을 기다리고 있어요. 회신이 도착하면 확인 결과를 안내합니다.</p>
      <details><summary>보낸 메일 보기</summary><p>${escape(data.request_message).replaceAll('\n', '<br>')}</p></details>
      <div class="actions"><a class="button primary" target="_blank" rel="noopener noreferrer" href="${escape(data.host_url)}">숙소 역할로 답변하기</a></div></section>${precheckin}`;
  }
  if (data.status === 'pending' && data.delivery === 'manual') {
    return `<section class="card compact"><h2>숙소에 확인 요청 보내기</h2>
      <p>아래 문구를 예약 플랫폼의 숙소 메시지나 기존 연락 채널에 붙여넣으세요.</p>
      <textarea readonly id="inquiry" aria-label="숙소 문의 문구" rows="5">${escape(data.request_message)}</textarea>
      <div class="actions">
        <button type="button" class="primary" data-copy="inquiry">보낼 문구 복사</button>
        ${data.demo && data.host_url ? `<a class="button" target="_blank" rel="noopener noreferrer" href="${escape(data.host_url)}">숙소 역할로 답변하기</a>` : ''}
      </div></section>${precheckin}`;
  }
  if (data.status === 'pending') {
    const status = data.followup_delivery === 'sent' ? '답변이 없어 재요청 · 숙소 답변 대기'
      : {queued: '메일 발송 대기 중', sending: '숙소에 메일 보내는 중', sent: '확인 요청 메일 전송됨 · 숙소 답변 대기',
      unknown: '메일 발송 결과를 확인할 수 없어요'}[data.delivery];
    const reminder = data.followup_delivery === 'sent' ? '<p class="notice">정해둔 답변 대기 시간이 지나 재요청 메일을 보냈어요. 숙소의 답변을 계속 기다립니다.</p>' : '';
    return `<section class="card compact"><h2>${status}</h2><p>${escape(data.delivery_explainer || '')}</p>${reminder}<p class="recipient">받는 주소 · ${escape(data.property_email)}</p>
      ${data.delivery === 'sent' ? `<details><summary>보낸 확인 요청 내용</summary><p>${escape(data.request_message).replaceAll('\n', '<br>')}</p></details>` : ''}</section>${precheckin}`;
  }
  if (data.follow_up) return messageCard('예약 플랫폼에 보낼 문의', 'follow-up', data.follow_up, '문의 초안 복사') + precheckin;
  if (data.demo && (data.passport !== 'none' || data.status === 'replied')) {
    return `<section class="card compact"><a class="button" target="_blank" rel="noopener noreferrer" href="${escape(data.host_url)}">숙소 역할 화면 다시 열기</a></section>${precheckin}`;
  }
  return precheckin;
}

function hostForm(data, strings) {
  if (!['pending', 'replied'].includes(data.status)) return '';
  return `<section class="card compact"><h2>${strings.reply}</h2><form class="staff-form" id="host-form">
    <p class="form-hint">${strings.hint} 예약이 등록되어 있어도 요청한 도착 시각에 입실할 수 없다면 ‘입실 불가’를 선택해 주세요.</p>
    <div><label for="outcome">${strings.outcome}</label><select id="outcome" required>
      <option value="">${strings.select}</option><option value="confirmed">${strings.confirmed}</option>
      <option value="missing">${strings.missing}</option><option value="unavailable">${strings.unavailable}</option>
      <option value="replied">${strings.replyOnly}</option>
    </select></div>
    <div><label for="host-note">${strings.note} <small>(${strings.evidenceRequired})</small></label><textarea id="host-note" rows="3" maxlength="500" placeholder="${escape(strings.replyHint)}"></textarea><small>${strings.evidenceHelp}</small></div>
    <button id="send-reply" class="primary" type="submit">${strings.send}</button></form></section>`;
}

function statusSteps(data, strings) {
  const terminal = ['confirmed', 'missing', 'unavailable'].includes(data.status);
  const requestSent = ['sent', 'demo_sent'].includes(data.delivery) || terminal || data.status === 'replied';
  const replyReceived = Boolean(data.reply_at);
  const steps = [
    {label: strings.stepBooking, done: true},
    {label: strings.stepRequest, done: requestSent},
    {label: strings.stepReply, done: replyReceived},
    {label: strings.stepResult, done: terminal},
  ];
  const active = terminal ? -1 : !requestSent ? 1 : !replyReceived ? 2 : 3;
  return `<ol class="status-steps" aria-label="${strings.stepLabel}">${steps.map((step, index) =>
    `<li class="${step.done ? 'done' : index === active ? 'active' : ''}" ${index === active ? 'aria-current="step"' : ''}><span>${step.done ? '✓' : index + 1}</span><strong>${step.label}</strong></li>`
  ).join('')}</ol>`;
}

function render(data) {
  const stamp = JSON.stringify(data);
  if (lastState === stamp) return;
  lastState = stamp;
  const hostDraft = byId('host-note')?.value ?? '';
  const hostOutcome = byId('outcome')?.value ?? '';
  const b = data.booking;
  const lang = role === 'host' ? b.language : 'ko';
  const strings = messages[lang];
  document.documentElement.lang = lang;
  if (role === 'host') byId('role-label').textContent = strings.host;
  const replyDate = data.reply_at && new Date(data.reply_at).toLocaleString(lang, {dateStyle: 'medium', timeStyle: 'short'});
  const awaitingSend = role === 'traveler' && data.status === 'pending' && ['queued', 'sending', 'sent', 'unknown'].includes(data.delivery);
  const deliveryLabels = {queued: '확인 요청 메일 발송 대기', sending: '확인 요청 메일 전송 중', sent: '숙소 예약 확인 답변 대기', unknown: '메일 발송 결과 미확인'};
  const label = awaitingSend && data.followup_delivery === 'sent' ? '무응답 재요청 전송 · 답변 대기'
    : awaitingSend ? deliveryLabels[data.delivery] : strings[data.status];
  const intro = role === 'host' && data.status === 'pending' ? strings.intro
    : awaitingSend ? (data.delivery_explainer || '숙소에 보낼 확인 메일의 전송 상태를 확인하고 있어요.')
    : data.confirmation || '숙소 담당자의 회신을 기다리고 있어요.';
  const details = `${fact(strings.guest, b.guest)}${fact(strings.reference, b.reference)}${fact(strings.date, b.check_in)}${b.check_out ? fact(strings.checkOut, b.check_out) : ''}${b.hotel_reference ? fact(strings.hotelReference, b.hotel_reference) : ''}${fact(strings.arrival, b.arrival || strings.unspecified)}`;
  byId('detail').innerHTML = `<section class="card">
    <span class="status ${data.status}" role="status">${label}</span>
    <h1>${escape(b.property_name)}</h1>
    <p class="intro">${intro}</p>
    <dl class="facts">${details}</dl>
    ${data.one_touch_demo ? `<div class="automation-summary"><strong>처리 내역</strong><ol><li>예약 정보 확인</li><li>숙소 확인 요청 발송</li><li>미회신 후 재요청</li><li>숙소 답변 수신</li><li>예약 확인 결과 안내</li></ol><a class="button" href="/">다른 예약 확인하기</a></div>` : ''}
    ${role === 'traveler' ? statusSteps(data, strings) : ''}
    ${data.reason ? `<section class="reply-evidence"><h2>${strings.replyEvidence}</h2><p>${escape(data.reason)}</p>${replyDate ? `<small>${strings.replyAt} · ${escape(replyDate)}</small>` : ''}</section>` : ''}
    ${role === 'traveler' && data.notification === 'sent' ? '<p class="notice">회신 알림 이메일을 보냈어요.</p>' : ''}
  </section>${role === 'traveler' ? travelerActions(data) : hostForm(data, strings)}`;

  if (role === 'host' && byId('host-note')) byId('host-note').value = hostDraft;
  if (role === 'host' && byId('outcome')) {
    byId('outcome').value = hostOutcome;
    byId('host-note').required = ['confirmed', 'missing', 'unavailable'].includes(hostOutcome);
  }

  const outcome = byId('outcome');
  outcome?.addEventListener('change', () => {
    byId('host-note').required = ['confirmed', 'missing', 'unavailable'].includes(outcome.value);
    const reference = b.hotel_reference || b.reference;
    byId('host-note').placeholder = outcome.value === 'confirmed'
      ? strings.confirmedHint.replaceAll('{reference}', reference).replaceAll('{date}', b.check_in)
      : outcome.value === 'missing' ? strings.missingHint
      : outcome.value === 'unavailable' ? strings.unavailableHint
      : strings.replyHint;
  });
  byId('host-form')?.addEventListener('submit', event => {
    event.preventDefault();
    mutate(byId('send-reply'), `${endpoint}/reply`, post({status: outcome.value, reason: byId('host-note').value}));
  });
  byId('precheckin-complete')?.addEventListener('click', event => mutate(event.currentTarget, `/api/traveler/${encodeURIComponent(token)}/precheckin-complete`, {method: 'POST'}));
  byId('precheckin-open')?.addEventListener('click', event => {
    const url = event.currentTarget.dataset.url;
    if (window.confirm(`숙소 공식 안내에서 이 도메인을 확인했나요?\n${new URL(url).hostname}`)) {
      window.open(url, '_blank', 'noopener,noreferrer');
    }
  });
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
