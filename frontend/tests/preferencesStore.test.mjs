import test from 'node:test';
import assert from 'node:assert/strict';
import { createPinia, setActivePinia } from 'pinia';
import { useAuthStore } from '../src/stores/authStore.js';
import { usePreferencesStore } from '../src/stores/preferencesStore.js';

const AUTH_STORAGE_KEY = 'enterprise_ai_auth_v1';
const PREFS_STORAGE_KEY = 'enterprise_ai_user_prefs_v1';

const DEMO_USERS = [
  'employee',
  'emp_rd',
  'mgr_it',
  'mgr_hr',
  'manager',
  'mgr_finance',
  'mgr_security',
  'mgr_cs',
  'admin',
];

function createMemoryStorage(initial = {}) {
  const store = new Map(Object.entries(initial));
  return {
    getItem(key) {
      return store.has(key) ? store.get(key) : null;
    },
    setItem(key, value) {
      store.set(String(key), String(value));
    },
    removeItem(key) {
      store.delete(key);
    },
    clear() {
      store.clear();
    },
    dump() {
      return Object.fromEntries(store.entries());
    },
  };
}

function createDocumentStub() {
  const classes = new Set();
  return {
    documentElement: {
      classList: {
        add(cls) {
          classes.add(cls);
        },
        remove(cls) {
          classes.delete(cls);
        },
        contains(cls) {
          return classes.has(cls);
        },
      },
    },
  };
}

function setupEnv(initialStorage = {}) {
  const storage = createMemoryStorage(initialStorage);
  const doc = createDocumentStub();
  globalThis.localStorage = storage;
  globalThis.document = doc;
  const pinia = createPinia();
  setActivePinia(pinia);
  return { storage, doc, pinia };
}

function makeAuthPayload(username, role = 'employee') {
  return JSON.stringify({
    token: `tok_${username}`,
    user: {
      username,
      display_name: username,
      role,
    },
  });
}

function readPersistedPrefs(storage) {
  const raw = storage.getItem(PREFS_STORAGE_KEY);
  return raw ? JSON.parse(raw) : null;
}

test('1. 9 demo accounts maintain strict per-account mute isolation', () => {
  setupEnv();
  const prefs = usePreferencesStore();

  for (const mutedUser of DEMO_USERS) {
    prefs.handleIdentityChange(mutedUser);
    assert.equal(prefs.ticketNotifyPublic, true);
    prefs.setTicketNotifyPublic(false);
    assert.equal(prefs.ticketNotifyPublic, false);

    for (const otherUser of DEMO_USERS) {
      prefs.handleIdentityChange(otherUser);
      assert.equal(
        prefs.ticketNotifyPublic,
        otherUser !== mutedUser,
        `expected ${otherUser} isolation while ${mutedUser} is muted`
      );
    }

    prefs.handleIdentityChange(mutedUser);
    prefs.setTicketNotifyPublic(true);
    assert.equal(prefs.ticketNotifyPublic, true);
  }
});

test('2. self-registered account (alice_dev) is bidirectionally isolated from all 9 demo accounts', () => {
  setupEnv();
  const prefs = usePreferencesStore();

  prefs.handleIdentityChange('alice_dev');
  assert.equal(prefs.ticketNotifyPublic, true);
  prefs.setTicketNotifyPublic(false);
  assert.equal(prefs.ticketNotifyPublic, false);

  for (const demoUser of DEMO_USERS) {
    prefs.handleIdentityChange(demoUser);
    assert.equal(prefs.ticketNotifyPublic, true);
  }

  prefs.handleIdentityChange('mgr_security');
  prefs.setTicketNotifyPublic(false);
  prefs.handleIdentityChange('alice_dev');
  prefs.setTicketNotifyPublic(true);

  assert.equal(prefs.ticketNotifyPublic, true);
  prefs.handleIdentityChange('mgr_security');
  assert.equal(prefs.ticketNotifyPublic, false);
});

test('3. new accounts default to true and toggleTicketNotifyPublic writes only active key', () => {
  const { storage } = setupEnv();
  const prefs = usePreferencesStore();

  prefs.handleIdentityChange('bob_new');
  assert.equal(prefs.ticketNotifyPublic, true);

  prefs.toggleTicketNotifyPublic();
  assert.equal(prefs.ticketNotifyPublic, false);
  assert.deepEqual(prefs.ticketNotifyByUser, { bob_new: false });

  const persisted = readPersistedPrefs(storage);
  assert.deepEqual(persisted.ticketNotifyByUser, { bob_new: false });
  assert.equal('ticketNotifyPublic' in persisted, false);

  prefs.toggleTicketNotifyPublic();
  assert.equal(prefs.ticketNotifyPublic, true);
  assert.deepEqual(readPersistedPrefs(storage).ticketNotifyByUser, { bob_new: true });
});

test('4. per-account preferences persist across reload (fresh Pinia instance)', () => {
  const { storage } = setupEnv();
  const firstPrefs = usePreferencesStore();

  firstPrefs.handleIdentityChange('employee');
  firstPrefs.setTicketNotifyPublic(false);
  firstPrefs.handleIdentityChange('mgr_it');
  firstPrefs.setTicketNotifyPublic(true);
  firstPrefs.handleIdentityChange('alice_dev');
  firstPrefs.setTicketNotifyPublic(false);
  firstPrefs.handleIdentityChange('admin');
  firstPrefs.setTicketNotifyPublic(false);

  const reloadedPinia = createPinia();
  setActivePinia(reloadedPinia);
  const secondPrefs = usePreferencesStore();

  secondPrefs.handleIdentityChange('employee');
  assert.equal(secondPrefs.ticketNotifyPublic, false);
  secondPrefs.handleIdentityChange('mgr_it');
  assert.equal(secondPrefs.ticketNotifyPublic, true);
  secondPrefs.handleIdentityChange('alice_dev');
  assert.equal(secondPrefs.ticketNotifyPublic, false);
  secondPrefs.handleIdentityChange('admin');
  assert.equal(secondPrefs.ticketNotifyPublic, false);
  secondPrefs.handleIdentityChange('mgr_hr');
  assert.equal(secondPrefs.ticketNotifyPublic, true);
  assert.equal('ticketNotifyPublic' in readPersistedPrefs(storage), false);
});

test('5. legacy ticketNotifyPublic migrates only to boot-authenticated user and strips old key', () => {
  const { storage } = setupEnv({
    [AUTH_STORAGE_KEY]: makeAuthPayload('mgr_it', 'manager'),
    [PREFS_STORAGE_KEY]: JSON.stringify({
      theme: 'light',
      chatDensity: 'compact',
      autoCollapseThought: false,
      ticketNotifyPublic: false,
    }),
  });

  const prefs = usePreferencesStore();
  assert.equal(prefs.theme, 'light');
  assert.equal(prefs.chatDensity, 'compact');
  assert.equal(prefs.autoCollapseThought, false);
  assert.equal(prefs.activeUsername, 'mgr_it');
  assert.equal(prefs.ticketNotifyPublic, false);

  const persisted = readPersistedPrefs(storage);
  assert.equal('ticketNotifyPublic' in persisted, false);
  assert.deepEqual(persisted.ticketNotifyByUser, { mgr_it: false });

  for (const otherUser of [...DEMO_USERS.filter((u) => u !== 'mgr_it'), 'alice_dev']) {
    prefs.handleIdentityChange(otherUser);
    assert.equal(prefs.ticketNotifyPublic, true);
  }
});

test('6. legacy ticketNotifyPublic with unauthenticated boot does not leak to future logins', () => {
  const { storage } = setupEnv({
    [PREFS_STORAGE_KEY]: JSON.stringify({
      theme: 'dark',
      ticketNotifyPublic: false,
    }),
  });

  const prefs = usePreferencesStore();
  assert.equal(prefs.activeUsername, '');
  assert.equal(prefs.ticketNotifyPublic, true);
  assert.deepEqual(prefs.ticketNotifyByUser, {});

  const afterBoot = readPersistedPrefs(storage);
  assert.equal('ticketNotifyPublic' in afterBoot, false);
  assert.deepEqual(afterBoot.ticketNotifyByUser, {});

  prefs.handleIdentityChange('alice_dev');
  assert.equal(prefs.ticketNotifyPublic, true);

  // Simulate subsequent reload with newly logged-in alice_dev
  storage.setItem(AUTH_STORAGE_KEY, makeAuthPayload('alice_dev', 'employee'));
  setActivePinia(createPinia());
  const reloadedPrefs = usePreferencesStore();
  assert.equal(reloadedPrefs.activeUsername, 'alice_dev');
  assert.equal(reloadedPrefs.ticketNotifyPublic, true);
});

test('7. ticketNotifyByUser takes precedence over residual legacy ticketNotifyPublic', () => {
  const { storage } = setupEnv({
    [PREFS_STORAGE_KEY]: JSON.stringify({
      ticketNotifyByUser: { employee: false, mgr_hr: true },
      ticketNotifyPublic: false,
    }),
  });

  const prefs = usePreferencesStore();
  prefs.handleIdentityChange('employee');
  assert.equal(prefs.ticketNotifyPublic, false);
  prefs.handleIdentityChange('mgr_hr');
  assert.equal(prefs.ticketNotifyPublic, true);
  prefs.handleIdentityChange('admin');
  assert.equal(prefs.ticketNotifyPublic, true);

  prefs.setChatDensity('compact');
  const persisted = readPersistedPrefs(storage);
  assert.equal('ticketNotifyPublic' in persisted, false);
  assert.deepEqual(persisted.ticketNotifyByUser, { employee: false, mgr_hr: true });
});

test('8. invalid, empty, and prototype-pollution usernames are safely ignored', () => {
  const { storage } = setupEnv();
  const prefs = usePreferencesStore();

  prefs.handleIdentityChange('  mgr_it  ');
  assert.equal(prefs.activeUsername, 'mgr_it');
  prefs.setTicketNotifyPublic(false);

  const invalidUsers = [
    '',
    '   ',
    null,
    undefined,
    'undefined',
    'null',
    'UNDEFINED',
    'NULL',
    '__proto__',
    'constructor',
    'prototype',
    '  __PROTO__  ',
  ];

  for (const invalid of invalidUsers) {
    prefs.handleIdentityChange(invalid);
    assert.equal(prefs.activeUsername, '');
    assert.equal(prefs.ticketNotifyPublic, true);
    prefs.setTicketNotifyPublic(false);
    prefs.toggleTicketNotifyPublic();
    assert.equal(prefs.ticketNotifyPublic, true);
  }

  assert.deepEqual(prefs.ticketNotifyByUser, { mgr_it: false });
  assert.deepEqual(readPersistedPrefs(storage).ticketNotifyByUser, { mgr_it: false });
  assert.equal(({}).polluted, undefined);
  assert.equal(Object.prototype.hasOwnProperty.call(Object.prototype, 'mgr_it'), false);
});

test('9. corrupted JSON, non-object storage, and non-boolean map entries recover safely', () => {
  for (const badRaw of ['{bad json', '[]', '123', '"hello"', 'null']) {
    setupEnv({ [PREFS_STORAGE_KEY]: badRaw });
    const prefs = usePreferencesStore();
    assert.equal(prefs.theme, 'dark');
    assert.equal(prefs.chatDensity, 'comfortable');
    assert.equal(prefs.autoCollapseThought, true);
    assert.deepEqual(prefs.ticketNotifyByUser, {});
    prefs.handleIdentityChange('employee');
    assert.equal(prefs.ticketNotifyPublic, true);
  }

  setupEnv({
    [PREFS_STORAGE_KEY]:
      '{"ticketNotifyByUser":{"employee":false,"mgr_it":"false","admin":0,"emp_rd":null,"":false,"undefined":false,"null":false,"__proto__":false,"constructor":false,"prototype":false,"  alice_dev  ":false}}',
  });
  const prefs = usePreferencesStore();
  assert.deepEqual(prefs.ticketNotifyByUser, { employee: false, alice_dev: false });
  assert.equal(Object.prototype.hasOwnProperty.call(prefs.ticketNotifyByUser, '__proto__'), false);
  assert.equal(Object.prototype.hasOwnProperty.call(prefs.ticketNotifyByUser, 'constructor'), false);
  assert.equal(Object.prototype.hasOwnProperty.call(prefs.ticketNotifyByUser, 'prototype'), false);

  prefs.handleIdentityChange('mgr_it');
  assert.equal(prefs.ticketNotifyPublic, true);
  prefs.handleIdentityChange('employee');
  assert.equal(prefs.ticketNotifyPublic, false);
  prefs.handleIdentityChange('alice_dev');
  assert.equal(prefs.ticketNotifyPublic, false);
});

test('10. falls back to authStore before explicit identity change and blocks fallback after logout', () => {
  setupEnv({
    [AUTH_STORAGE_KEY]: makeAuthPayload('mgr_it', 'manager'),
  });
  const auth = useAuthStore();
  const prefs = usePreferencesStore();

  // Before explicit handleIdentityChange: reads authStore reactively
  assert.equal(prefs.activeUsername, 'mgr_it');
  prefs.setTicketNotifyPublic(false);
  assert.deepEqual(prefs.ticketNotifyByUser, { mgr_it: false });

  auth.user = { username: 'emp_rd', display_name: 'emp_rd', role: 'employee' };
  assert.equal(prefs.activeUsername, 'emp_rd');
  assert.equal(prefs.ticketNotifyPublic, true);

  // Explicit logout must NOT fall back to residual authStore.currentUsername
  prefs.handleIdentityChange('');
  assert.equal(prefs.activeUsername, '');
  assert.equal(prefs.ticketNotifyPublic, true);
  prefs.setTicketNotifyPublic(false);
  assert.deepEqual(prefs.ticketNotifyByUser, { mgr_it: false });

  // Explicit switch to emp_rd tracks emp_rd again
  prefs.handleIdentityChange('emp_rd');
  assert.equal(prefs.activeUsername, 'emp_rd');
  assert.equal(prefs.ticketNotifyPublic, true);
  prefs.setTicketNotifyPublic(false);
  assert.deepEqual(prefs.ticketNotifyByUser, { mgr_it: false, emp_rd: false });
});