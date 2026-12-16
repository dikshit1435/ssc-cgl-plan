/* Firebase wrapper for the SSC CGL site and admin page.
   Every Firebase call goes through here, so the pages never touch the SDK directly.
   ?mock=1 on localhost swaps in a fake user + in-memory Firestore (kept in localStorage) for testing. */
const SDK = 'https://www.gstatic.com/firebasejs/13.4.0/';
const CONFIG = {apiKey:"AIzaSyDwMxRElptoxg4WQev_G9EI8yH1trJBf-k",authDomain:(location.hostname==="dikshit1435.github.io"?"dikshit1435.github.io":"ssc-cgl-plan.firebaseapp.com"),projectId:"ssc-cgl-plan",storageBucket:"ssc-cgl-plan.firebasestorage.app",messagingSenderId:"289624383365",appId:"1:289624383365:web:be02fef14c8810f6202eec"};
const RECAPTCHA_KEY = '6LfcUUMuAAAAAILavBulyR9SyioOjfNhzae3QuMQ';
export const ADMIN_EMAIL = 'dikshit.d.k.2002@gmail.com';
/* First model answered in tests; the others are tried only if a model name is not found. */
/* Tracking: 'full' = every event batched + progress sync (default); 'lean' = Firestore writes only on
   test/quiz submits, day_complete and one session_start a day (save the free write quota).
   Admin can override it without a redeploy in config/app {trackMode}. */
export const TRACK_MODE = 'full';
export const AI_MODELS = ['gemini-3.5-flash-lite', 'gemini-3.8-flash', 'gemini-2.5-flash-lite'];

const isLocal = ['localhost', '127.0.0.1'].includes(location.hostname);
export const MOCK = isLocal && /[?&]mock=1\b/.test(location.search);

/* Turns Firestore Timestamps into plain milliseconds, deep. */
const plain = v => {
  if (v && typeof v === 'object') {
    if (typeof v.toMillis === 'function') return v.toMillis();
    if (Array.isArray(v)) return v.map(plain);
    const o = {}; for (const k in v) o[k] = plain(v[k]); return o;
  }
  return v;
};

let cached = null;
export function connect() { return cached || (cached = MOCK ? mockApi() : realApi()); }

/* ---------------- real Firebase ---------------- */
async function realApi() {
  const [A, AU, FS] = await Promise.all([
    import(SDK + 'firebase-app.js'), import(SDK + 'firebase-auth.js'), import(SDK + 'firebase-firestore.js')]);
  const app = A.initializeApp(CONFIG);
  /* App Check (reCAPTCHA Enterprise) right after initializeApp; if it fails the site still works. */
  try {
    const AC = await import(SDK + 'firebase-app-check.js');
    AC.initializeAppCheck(app, {provider: new AC.ReCaptchaEnterpriseProvider(RECAPTCHA_KEY), isTokenAutoRefreshEnabled: true});
  } catch (e) { console.warn('App Check not started', e); }
  const auth = AU.getAuth(app);
  try { await AU.setPersistence(auth, AU.browserLocalPersistence); } catch (e) {}
  let db;
  try { db = FS.initializeFirestore(app, {localCache: FS.persistentLocalCache({tabManager: FS.persistentMultipleTabManager()})}); }
  catch (e) { db = FS.getFirestore(app); }
  const provider = new AU.GoogleAuthProvider();
  provider.setCustomParameters({prompt: 'select_account'});
  const redirectDone = AU.getRedirectResult(auth).catch(e => { console.warn('redirect sign-in', e && e.code); return null; });
  const userRef = uid => FS.doc(db, 'users', uid);
  const toUser = u => u && {uid: u.uid, name: u.displayName || (u.email || '').split('@')[0], email: u.email || '', photo: u.photoURL || '', verified: !!u.emailVerified};

  const fieldsFor = (w, extra = {}) => {
    const out = {...extra};
    for (const [k, v] of Object.entries(w.set || {})) out[k] = v;
    for (const [k, v] of Object.entries(w.inc || {})) if (v) out[k] = FS.increment(v);
    for (const [k, v] of Object.entries(w.union || {})) if (v && v.length) out[k] = FS.arrayUnion(...v);
    for (const k of w.stamp || []) out[k] = FS.serverTimestamp();
    return out;
  };

  return {
    mock: false, app,
    onUser: cb => AU.onAuthStateChanged(auth, u => cb(toUser(u))),
    currentUser: () => toUser(auth.currentUser),
    redirectDone,
    async signIn() {
      try { return toUser((await AU.signInWithPopup(auth, provider)).user); }
      catch (e) {
        const c = e && e.code || '';
        if (/popup-blocked|operation-not-supported|web-storage-unsupported/.test(c)) {
          await AU.signInWithRedirect(auth, provider); return null;
        }
        throw e;
      }
    },
    signInRedirect: () => AU.signInWithRedirect(auth, provider),
    /* email + password: sign in, or make the account when this email has none (no verify step).
       Wrong password comes back as invalid-credential too, so a failed create with email-already-in-use = wrong password. */
    async emailSignIn(email, pass) {
      try { return toUser((await AU.signInWithEmailAndPassword(auth, email, pass)).user); }
      catch (e) {
        if (!/user-not-found|invalid-credential|invalid-login-credentials/.test(e && e.code || '')) throw e;
        try { return toUser((await AU.createUserWithEmailAndPassword(auth, email, pass)).user); }
        catch (x) { throw (x && x.code) === 'auth/email-already-in-use' ? Object.assign(new Error('wrong password'), {code: 'auth/wrong-password'}) : x; }
      }
    },
    resetPassword: email => AU.sendPasswordResetEmail(auth, email),
    signOut: () => AU.signOut(auth),
    async getUser(uid) { const s = await FS.getDoc(userRef(uid)); return s.exists() ? plain(s.data()) : null; },
    createUser: (uid, data) => FS.setDoc(userRef(uid), {...data, createdAt: FS.serverTimestamp(), lastSeen: FS.serverTimestamp()}, {merge: true}),
    /* w = {set:{'a.b':v}, inc:{'sum.x':n}, union:{field:[...]}, stamp:['lastSeen']}; dotted keys = nested field paths */
    updateUser: (uid, w) => FS.updateDoc(userRef(uid), fieldsFor(w)),
    addEvents: (uid, id, sid, ev) => FS.setDoc(FS.doc(db, 'users', uid, 'events', id), {at: FS.serverTimestamp(), sid, ev}),
    /* "another way to study" requests from Settings: {uid, text, asked (device time), at (server time)} */
    addViewRequest: (uid, text, asked) => FS.addDoc(FS.collection(db, 'view_requests'), {uid, text, asked, at: FS.serverTimestamp()}),
    async listUsers() { const s = await FS.getDocs(FS.collection(db, 'users')); return s.docs.map(d => ({id: d.id, ...plain(d.data())})); },
    async listEvents(uid, {n = 20, after = null} = {}) {
      const parts = [FS.collection(db, 'users', uid, 'events'), FS.orderBy('at', 'desc')];
      if (after) parts.push(FS.startAfter(after));
      parts.push(FS.limit(n));
      const s = await FS.getDocs(FS.query(...parts));
      return {docs: s.docs.map(d => ({id: d.id, ...plain(d.data())})), next: s.docs.length === n ? s.docs[s.docs.length - 1] : null};
    },
    /* admin current-affairs questions (ca/{autoId}) and hide lists (news_hidden/{id}, ca_hidden/{id}) */
    async listCa(n = 200) { const s = await FS.getDocs(FS.query(FS.collection(db, 'ca'), FS.orderBy('date', 'desc'), FS.limit(n))); return s.docs.map(d => ({id: d.id, ...plain(d.data())})); },
    async addCa(data) { const r = await FS.addDoc(FS.collection(db, 'ca'), {...data, at: FS.serverTimestamp()}); return r.id; },
    updateCa: (id, data) => FS.updateDoc(FS.doc(db, 'ca', id), {...data, at: FS.serverTimestamp()}),
    deleteCa: id => FS.deleteDoc(FS.doc(db, 'ca', id)),
    async listIds(coll) { const s = await FS.getDocs(FS.collection(db, coll)); return s.docs.map(d => ({id: d.id, ...plain(d.data())})); },
    trackMode: TRACK_MODE,
    async loadTrackMode() { try { const s = await FS.getDoc(FS.doc(db, 'config', 'app')); const m = s.exists() && s.data().trackMode; return m === 'lean' || m === 'full' ? m : TRACK_MODE; } catch (e) { return TRACK_MODE; } },
    async setTrackMode(m) { await FS.setDoc(FS.doc(db, 'config', 'app'), {trackMode: m, at: FS.serverTimestamp(), by: (auth.currentUser || {}).email || ''}, {merge: true}); },
    hide: (coll, id, data) => FS.setDoc(FS.doc(db, coll, id), {...data, at: FS.serverTimestamp()}),
    unhide: (coll, id) => FS.deleteDoc(FS.doc(db, coll, id)),
    /* full access: access_req/{uid} = student's request, access/{uid} = admin's yes ({full:true}) */
    async getAccess(uid) { const s = await FS.getDoc(FS.doc(db, 'access', uid)); return s.exists() ? plain(s.data()) : null; },
    async getAccessReq(uid) { const s = await FS.getDoc(FS.doc(db, 'access_req', uid)); return s.exists() ? plain(s.data()) : null; },
    requestAccess: (uid, data) => FS.setDoc(FS.doc(db, 'access_req', uid), {...data, at: FS.serverTimestamp()}),
    grantAccess: (uid, data) => FS.setDoc(FS.doc(db, 'access', uid), {...data, full: true, at: FS.serverTimestamp(), by: (auth.currentUser || {}).email || ''}),
    removeAccess: uid => FS.deleteDoc(FS.doc(db, 'access', uid)),
    deleteAccessReq: uid => FS.deleteDoc(FS.doc(db, 'access_req', uid)),
    async ask(system, prompt) {
      const AI = await import(SDK + 'firebase-ai.js');
      const ai = AI.getAI(app, {backend: new AI.GoogleAIBackend()});
      let last;
      for (const model of AI_MODELS) {
        try {
          const m = AI.getGenerativeModel(ai, {model, systemInstruction: system}, {timeout: 150000});
          const r = await m.generateContent(prompt);
          return {text: r.response.text(), model};
        } catch (e) {
          last = e;
          if (!/not[ _-]?found|404|is not supported|unsupported model/i.test(String(e && (e.message || e)))) break;
        }
      }
      throw last;
    }
  };
}

/* ---------------- mock (localhost + ?mock=1 only) ---------------- */
function mockApi() {
  const DBK = 'fbmock_db', UK = 'fbmock_user';
  const load = () => { try { return JSON.parse(localStorage.getItem(DBK)) || {users: {}, events: {}}; } catch (e) { return {users: {}, events: {}}; } };
  const save = db => { try { localStorage.setItem(DBK, JSON.stringify(db)); } catch (e) {} };
  const who = (location.search.match(/[?&]who=(\w+)/) || [])[1] || 'student';
  const FAKE = who === 'admin'
    ? {uid: 'admin-uid', name: 'Dikshit (admin)', email: ADMIN_EMAIL, photo: '', verified: true}
    : {uid: 'test-student-1', name: 'Test Student', email: 'test.student@gmail.com', photo: '', verified: true};
  let user = null; try { user = JSON.parse(sessionStorage.getItem(UK)); } catch (e) {}
  const subs = new Set();
  const emit = () => subs.forEach(cb => cb(user));
  const setPath = (obj, path, fn) => {
    const ks = path.split('.'); let o = obj;
    for (let i = 0; i < ks.length - 1; i++) { if (typeof o[ks[i]] !== 'object' || o[ks[i]] === null) o[ks[i]] = {}; o = o[ks[i]]; }
    o[ks.at(-1)] = fn(o[ks.at(-1)]);
  };
  const err = (code, msg) => Object.assign(new Error(msg || code), {code});
  const delay = () => new Promise(r => setTimeout(r, 30));
  /* test aid: counts student writes per kind (fbmock_writes) */
  const countWrite = k => { try { const c = JSON.parse(localStorage.getItem('fbmock_writes') || '{}'); c[k] = (c[k] || 0) + 1; localStorage.setItem('fbmock_writes', JSON.stringify(c)); } catch (e) {} };
  const api = {
    mock: true, db: () => load(),
    onUser(cb) { subs.add(cb); setTimeout(() => cb(user), 50); return () => subs.delete(cb); },
    currentUser: () => user,
    redirectDone: Promise.resolve(null),
    async signIn() { await delay(); user = FAKE; sessionStorage.setItem(UK, JSON.stringify(user)); emit(); return user; },
    signInRedirect() { return api.signIn(); },
    /* email accounts kept in fbmock_pw {email: password}; a new email makes the account */
    async emailSignIn(email, pass) {
      await delay(); let P = {}; try { P = JSON.parse(localStorage.getItem('fbmock_pw')) || {}; } catch (e) {}
      if (P[email] !== undefined && P[email] !== pass) throw err('auth/wrong-password');
      if (P[email] === undefined) { P[email] = pass; localStorage.setItem('fbmock_pw', JSON.stringify(P)); }
      user = {uid: 'em-' + email.replace(/[^\w]/g, '_'), name: email.split('@')[0], email, photo: '', verified: false};
      sessionStorage.setItem(UK, JSON.stringify(user)); emit(); return user;
    },
    async resetPassword(email) { await delay(); if (!/@/.test(email)) throw err('auth/invalid-email'); },
    async signOut() { user = null; sessionStorage.removeItem(UK); emit(); },
    async getUser(uid) { await delay(); const d = load().users[uid]; return d ? JSON.parse(JSON.stringify(d)) : null; },
    async createUser(uid, data) { countWrite('createUser'); await delay(); const db = load(); db.users[uid] = {...(db.users[uid] || {}), ...JSON.parse(JSON.stringify(data)), createdAt: (db.users[uid] || {}).createdAt || Date.now(), lastSeen: Date.now()}; save(db); },
    async updateUser(uid, w) { countWrite('updateUser');
      await delay(); const db = load(); const d = db.users[uid]; if (!d) throw err('not-found');
      for (const [k, v] of Object.entries(w.set || {})) setPath(d, k, () => JSON.parse(JSON.stringify(v)));
      for (const [k, v] of Object.entries(w.inc || {})) if (v) setPath(d, k, o => (+o || 0) + v);
      for (const [k, v] of Object.entries(w.union || {})) setPath(d, k, o => { const a = Array.isArray(o) ? o : []; v.forEach(x => { if (!a.some(y => JSON.stringify(y) === JSON.stringify(x))) a.push(x); }); return a; });
      for (const k of w.stamp || []) setPath(d, k, () => Date.now());
      api.writes = (api.writes || 0) + 1; save(db);
    },
    async addEvents(uid, id, sid, ev) { countWrite('addEvents');
      await delay(); const db = load(); const E = db.events[uid] || (db.events[uid] = {});
      if (E[id]) throw err('permission-denied', 'events are create-only');
      E[id] = {at: Date.now(), sid, ev: JSON.parse(JSON.stringify(ev))}; api.writes = (api.writes || 0) + 1; save(db);
    },
    async addViewRequest(uid, text, asked) { countWrite('addViewRequest'); await delay(); const db = load(); const id = 'vr' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6); (db.view_requests = db.view_requests || {})[id] = {uid, text, asked, at: Date.now()}; save(db); return id; },
    async listUsers() { await delay(); const db = load(); return Object.entries(db.users).map(([id, d]) => ({id, ...d})); },
    async listEvents(uid, {n = 20, after = null} = {}) {
      await delay(); const E = Object.entries(load().events[uid] || {}).map(([id, d]) => ({id, ...d})).sort((a, b) => b.at - a.at);
      const start = after ? E.findIndex(x => x.id === after.id) + 1 : 0; const docs = E.slice(start, start + n);
      return {docs, next: docs.length === n ? docs.at(-1) : null};
    },
    async listCa(n = 200) { await delay(); return Object.entries(load().ca || {}).map(([id, d]) => ({id, ...d})).sort((a, b) => (b.date || '').localeCompare(a.date || '')).slice(0, n); },
    async addCa(data) { await delay(); const db = load(); const id = 'ca' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6); (db.ca = db.ca || {})[id] = {...JSON.parse(JSON.stringify(data)), at: Date.now()}; save(db); return id; },
    async updateCa(id, data) { await delay(); const db = load(); if (!db.ca || !db.ca[id]) throw err('not-found'); db.ca[id] = {...db.ca[id], ...JSON.parse(JSON.stringify(data)), at: Date.now()}; save(db); },
    async deleteCa(id) { await delay(); const db = load(); if (db.ca) delete db.ca[id]; save(db); },
    async listIds(coll) { await delay(); return Object.entries(load()[coll] || {}).map(([id, d]) => ({id, ...d})); },
    trackMode: TRACK_MODE,
    async loadTrackMode() { await delay(); const m = ((load().config || {}).app || {}).trackMode; return m === 'lean' || m === 'full' ? m : TRACK_MODE; },
    async setTrackMode(m) { await delay(); const db = load(); db.config = db.config || {}; db.config.app = {trackMode: m, at: Date.now(), by: (user || {}).email || ''}; save(db); },
    async hide(coll, id, data) { await delay(); const db = load(); (db[coll] = db[coll] || {})[id] = {...JSON.parse(JSON.stringify(data || {})), at: Date.now()}; save(db); },
    async unhide(coll, id) { await delay(); const db = load(); if (db[coll]) delete db[coll][id]; save(db); },
    async getAccess(uid) { await delay(); const d = (load().access || {})[uid]; return d || null; },
    async getAccessReq(uid) { await delay(); const d = (load().access_req || {})[uid]; return d || null; },
    async requestAccess(uid, data) { await delay(); const db = load(); (db.access_req = db.access_req || {})[uid] = {...data, at: Date.now()}; save(db); },
    async grantAccess(uid, data) { await delay(); const db = load(); (db.access = db.access || {})[uid] = {...data, full: true, at: Date.now(), by: (user || {}).email || ''}; save(db); },
    async removeAccess(uid) { await delay(); const db = load(); if (db.access) delete db.access[uid]; save(db); },
    async deleteAccessReq(uid) { await delay(); const db = load(); if (db.access_req) delete db.access_req[uid]; save(db); },
    async ask(system, prompt) {
      await delay();
      if (/[?&]ai=fail\b/.test(location.search)) throw err('AI/api-not-enabled', 'Firebase AI Logic API has not been used in project ssc-cgl-plan before or it is disabled.');
      if (/[?&]ai=appcheck\b/.test(location.search)) throw err('AI/fetch-error', 'Error fetching from https://firebasevertexai.googleapis.com: [401 ] Firebase App Check token is invalid.');
      return {text: `(mock AI) I received ${prompt.length.toLocaleString()} characters of student data. With the real AI turned on, the answer to your question would appear here, using only that data.`, model: 'mock'};
    },
    seed() { const db = load(); if (Object.keys(db.users).length >= 4) return; seedStudents(db); save(db); }
  };
  if (who === 'admin' && /[?&]signed=1\b/.test(location.search) && !user) { user = FAKE; sessionStorage.setItem(UK, JSON.stringify(user)); }
  if (who !== 'admin' && /[?&]signed=1\b/.test(location.search) && !user) { user = FAKE; sessionStorage.setItem(UK, JSON.stringify(user)); }
  return Promise.resolve(api);
}

/* Fake students for admin testing (mock mode only). */
function seedStudents(db) {
  const names = [['Priya Sharma', 'priya.s'], ['Rahul Verma', 'rahulv99'], ['Aman Gupta', 'aman.g'], ['Neha Singh', 'nehasingh'], ['Vikas Yadav', 'vikas.y'], ['Sana Khan', 'sanak']];
  const topics = {m: ['Tables, squares, cubes + simplification', 'Number system', 'Percentage', 'Profit, loss, discount'], r: ['Number and letter series', 'Analogy', 'Odd one out', 'Coding-decoding'], e: ['Parts of speech', 'Tenses', 'Subject-verb agreement', 'Articles + prepositions'], g: ['Ancient history', 'Medieval history', 'Modern history I', 'Freedom struggle']};
  const now = Date.now(), DAY = 864e5;
  names.forEach(([name, mail], k) => {
    const uid = 'seed-' + (k + 1), week = [1, 3, 4, 2, 6, 1][k], ticks = [12, 70, 95, 40, 150, 3][k], made = now - (20 - k * 3) * DAY;
    const tp = {}; Object.entries(topics).forEach(([s, L]) => L.forEach((_, i) => { if (i < week) { const a = 8 + ((k + i) % 5); tp[s + '-' + i] = {n: L[i], a, c: Math.max(1, a - ((k * 3 + i * 2) % 7))}; } }));
    const vid = {'alozPFBFquE': {n: 2 + k, s: 600 + k * 400, t: 'Parts of speech · Rani Ma\'am'}, 'mly5surR8ec': {n: k % 3, s: k * 300, t: 'All Tenses in 4 Hours'}};
    /* day tests: passed days so far, some with retries, plus the current day still being tried */
    const dtest = {}, nd = [3, 12, 20, 6, 30, 1][k];
    for (let g = 0; g <= nd; g++) {
      const w = Math.floor(g / 7), d = g % 7; if (d === 6) continue;
      const cur = g === nd, tries = cur ? 1 + (k % 3) : 1 + ((k + g) % 3 === 0) + ((k + g) % 5 === 0), history = [];
      for (let t = 0; t < tries; t++) { const pass = !cur && t === tries - 1; history.push({score: pass ? 9 + ((k + g) % 2) : 5 + ((k + g + t) % 4), max: 10, at: made + g * DAY + t * 900e3, passed: pass}); }
      const weak = {}; if (tries > 1 || cur) { weak['r-' + (w % 4)] = {n: topics.r[w % 4], c: tries}; weak['m-' + (w % 4)] = {n: topics.m[w % 4], c: 1}; }
      dtest[w + '-' + d] = {best: Math.max(...history.map(h => h.score)), max: 10, tries, passed: !cur, at: history.at(-1).at, history, weak};
    }
    const dts = Object.values(dtest), dtSum = {taken: dts.reduce((a, e) => a + e.tries, 0), days: dts.length, passed: dts.filter(e => e.passed).length,
      firstAvg: Math.round(dts.reduce((a, e) => a + e.history[0].score * 10, 0) / dts.length), curTries: dtest[Math.floor(nd / 7) + '-' + nd % 7] ? dtest[Math.floor(nd / 7) + '-' + nd % 7].tries : 0, curDay: nd + 1};
    const hist = k % 2 ? [{k: 't1', n: 1, score: 88 + k * 9, max: 200, acc: 62 + k * 3, used: 3300, at: now - 5 * DAY, secs: [{s: 'g', c: 14, w: 6, sk: 5}, {s: 'r', c: 18, w: 4, sk: 3}, {s: 'm', c: 12, w: 8, sk: 5}, {s: 'e', c: 16, w: 5, sk: 4}]}] : [];
    db.users[uid] = {
      name, email: mail + '@gmail.com', photo: '', createdAt: made, lastSeen: now - [0.1, 0.5, 2, 9, 0.02, 30][k] * DAY, appVer: 'dev',
      device: {ua: ['Android · Chrome', 'iPhone · Safari', 'Windows · Chrome', 'Android · Chrome', 'Mac · Safari', 'Android · Chrome'][k], screen: '390x844', lang: k % 2 ? 'hi' : 'en', theme: k % 3 ? 'light' : 'dark'},
      progress: {done: {}, stat: {}, prac: {}, mres: {}, dtest, sect: {hist: week >= 5 ? [{k: 'sect', s: 'm', g: 33, score: 31, max: 50, c: 17, w: 6, sk: 2, used: 840, at: now - 3 * DAY}, {k: 'speed', s: 'm', g: 30, score: 14, max: 20, c: 7, w: 0, sk: 3, used: 290, at: now - 2 * DAY}, {k: 'sect', s: 'r', g: 40, score: 37, max: 50, c: 19, w: 2, sk: 4, used: 880, at: now - DAY}] : []}},
      sum: {ticks, tasks: 1000, pct: ticks / 10, days: Math.floor(ticks / 5), openUpTo: week * 7 - 3, week, day: week * 7 - 2,
        subj: {m: {d: Math.floor(ticks / 5), n: 154}, r: {d: Math.floor(ticks / 5), n: 154}, e: {d: Math.floor(ticks / 5), n: 154}, g: {d: Math.floor(ticks / 6), n: 154}, c: {d: Math.floor(ticks / 6), n: 154}, x: {d: k, n: 170}},
        sessions: 3 + k * 4, activeSec: 1800 + k * 5400, videosPlayed: 4 + k * 3, vidSec: 900 + k * 1200, pracAns: 40 + k * 30, pracCorrect: 25 + k * 22, pyqAns: k * 5, pyqCorrect: k * 3,
        streak: {cur: [2, 6, 0, 1, 14, 0][k], best: [4, 9, 5, 3, 21, 1][k], days: 3 + k * 5}, bm: k * 3, mist: [0, 8, 14, 3, 22, 0][k], unl: week >= 2 ? ['streak', 'bm', 'mist'].concat(week >= 3 ? ['news', 'ca'] : [], week >= 5 ? ['sect', 'speed'] : []) : [],
        ca: week >= 3 ? {n: 10 + k * 6, c: 6 + k * 4, quizzes: 2 + k, acc: Math.round((6 + k * 4) / (10 + k * 6) * 100)} : {n: 0, c: 0, quizzes: 0, acc: null},
        sect: week >= 5 ? {n: 2, by: {m: {best: 62, score: 31, max: 50, n: 1}, r: {best: 74, score: 37, max: 50, n: 1}}, last: {s: 'r', score: 37, max: 50, at: now - DAY}} : {n: 0, by: {}, last: null},
        speed: week >= 5 ? {n: 1, by: {m: {best: 70, score: 14, max: 20, n: 1}}, last: {s: 'm', score: 14, max: 20, at: now - 2 * DAY}} : {n: 0, by: {}, last: null},
        dt: dtSum, mocks: hist.length, best: hist.length ? {t1: {score: hist[0].score, max: 200}} : {}, last: hist.length ? {t1: {score: hist[0].score, max: 200, at: hist[0].at}} : {}, tp, vid},
      mockHist: hist, lastActivity: ['Watched video: Tenses', 'Mock T1 #1: 97/200', 'Ticked a task', 'Practice: Percentage 7/10', 'Opened Settings', 'Signed in'][k], lastActivityAt: now - [0.1, 0.5, 2, 9, 0.02, 30][k] * DAY
    };
    const ev = [{type: 'session_start', ua: db.users[uid].device.ua, scr: '390x844'}, {type: 'task_open', w: 0, d: 0, i: 0, s: 'm', topic: topics.m[0]}, {type: 'lesson_tab', tab: 'video', topic: topics.m[0]},
      {type: 'video_play', vid: 'alozPFBFquE', title: 'Parts of speech', topic: 'Parts of speech'}, {type: 'video_pause', vid: 'alozPFBFquE', title: 'Parts of speech', topic: 'Parts of speech', sec: 360, pos: 380},
      {type: 'practice_answer', s: 'm', i: 2, topic: 'Percentage', q: 3, chosen: 1, correct: false, ms: 42000}, {type: 'practice_answer', s: 'm', i: 2, topic: 'Percentage', q: 4, chosen: 2, correct: true, ms: 21000},
      {type: 'tick', id: '0-0-0', on: true, s: 'm', topic: topics.m[0]}, {type: 'session_end', dur: 1500, active: 1100}];
    db.events[uid] = {['seed' + k]: {at: now - k * 3600e3, sid: 's' + k, ev: ev.map((e, j) => ({t: now - k * 3600e3 - (ev.length - j) * 120e3, w: 0, d: 0, path: '#plan', ...e}))}};
  });
}
