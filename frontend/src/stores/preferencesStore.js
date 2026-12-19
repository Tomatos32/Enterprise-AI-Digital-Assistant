import { defineStore } from 'pinia';
import { ref, computed } from 'vue';
import { useAuthStore } from './authStore.js';

const PREFS_STORAGE_KEY = 'enterprise_ai_user_prefs_v1';
const INVALID_USER_KEYS = new Set(['undefined', 'null', '__proto__', 'constructor', 'prototype']);

const isPlainObject = (value) =>
  Boolean(value && typeof value === 'object' && !Array.isArray(value));

const normalizeUsername = (raw) => {
  if (typeof raw !== 'string') return '';
  const trimmed = raw.trim();
  if (!trimmed) return '';
  if (INVALID_USER_KEYS.has(trimmed.toLowerCase())) return '';
  return trimmed;
};

const sanitizeTicketNotifyMap = (rawMap) => {
  if (!isPlainObject(rawMap)) return {};
  const sanitized = {};
  for (const [rawKey, value] of Object.entries(rawMap)) {
    const username = normalizeUsername(rawKey);
    if (username && typeof value === 'boolean') {
      sanitized[username] = value;
    }
  }
  return sanitized;
};

const applyThemeToDom = (themeValue) => {
  if (typeof document === 'undefined' || !document.documentElement?.classList) return;
  if (themeValue === 'light') {
    document.documentElement.classList.remove('dark');
  } else {
    document.documentElement.classList.add('dark');
  }
};

export const usePreferencesStore = defineStore('preferences', () => {
  const initialTheme =
    typeof localStorage !== 'undefined' && localStorage.getItem('theme') === 'light'
      ? 'light'
      : 'dark';

  const loadSavedPrefs = () => {
    try {
      if (typeof localStorage === 'undefined') return {};
      const raw = localStorage.getItem(PREFS_STORAGE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return isPlainObject(parsed) ? parsed : {};
    } catch {
      return {};
    }
  };

  const readAuthUsernameSafe = () => {
    try {
      return normalizeUsername(useAuthStore().currentUsername);
    } catch {
      return '';
    }
  };

  const saved = loadSavedPrefs();
  const theme = ref(saved.theme === 'light' || saved.theme === 'dark' ? saved.theme : initialTheme);
  const chatDensity = ref(saved.chatDensity === 'compact' ? 'compact' : 'comfortable');
  const autoCollapseThought = ref(
    typeof saved.autoCollapseThought === 'boolean' ? saved.autoCollapseThought : true
  );

  const hasByUserMap = isPlainObject(saved.ticketNotifyByUser);
  const nextTicketNotifyMap = hasByUserMap
    ? sanitizeTicketNotifyMap(saved.ticketNotifyByUser)
    : {};
  const hasLegacyTicketNotify = !hasByUserMap && typeof saved.ticketNotifyPublic === 'boolean';
  if (hasLegacyTicketNotify) {
    const initUser = readAuthUsernameSafe();
    if (initUser) {
      nextTicketNotifyMap[initUser] = saved.ticketNotifyPublic;
    }
  }

  const ticketNotifyByUser = ref(nextTicketNotifyMap);
  const activeUsernameRef = ref('');
  const hasExplicitIdentity = ref(false);
  const isPreferencesOpen = ref(false);

  const isDark = computed(() => theme.value === 'dark');
  const resolvedUsername = computed(() =>
    hasExplicitIdentity.value ? activeUsernameRef.value : readAuthUsernameSafe()
  );
  const activeUsername = computed(() => resolvedUsername.value);
  const ticketNotifyPublic = computed(() => {
    const username = resolvedUsername.value;
    if (!username) return true;
    return Object.prototype.hasOwnProperty.call(ticketNotifyByUser.value, username)
      ? ticketNotifyByUser.value[username]
      : true;
  });

  const persist = () => {
    try {
      if (typeof localStorage === 'undefined') return;
      localStorage.setItem('theme', theme.value);
      localStorage.setItem(
        PREFS_STORAGE_KEY,
        JSON.stringify({
          theme: theme.value,
          chatDensity: chatDensity.value,
          autoCollapseThought: autoCollapseThought.value,
          ticketNotifyByUser: ticketNotifyByUser.value,
        })
      );
    } catch {
      // ignore storage errors
    }
  };

  if (hasLegacyTicketNotify) {
    persist();
  }

  const setTheme = (nextTheme) => {
    theme.value = nextTheme === 'light' ? 'light' : 'dark';
    applyThemeToDom(theme.value);
    persist();
  };

  const toggleTheme = () => {
    setTheme(theme.value === 'dark' ? 'light' : 'dark');
  };

  const setChatDensity = (density) => {
    chatDensity.value = density === 'compact' ? 'compact' : 'comfortable';
    persist();
  };

  const setAutoCollapseThought = (value) => {
    autoCollapseThought.value = Boolean(value);
    persist();
  };

  const setTicketNotifyPublic = (value) => {
    const username = resolvedUsername.value;
    if (!username) return;
    ticketNotifyByUser.value = {
      ...ticketNotifyByUser.value,
      [username]: Boolean(value),
    };
    persist();
  };

  const toggleTicketNotifyPublic = () => {
    setTicketNotifyPublic(!ticketNotifyPublic.value);
  };

  const handleIdentityChange = (username) => {
    hasExplicitIdentity.value = true;
    activeUsernameRef.value = normalizeUsername(username);
  };

  const openPreferencesModal = () => {
    isPreferencesOpen.value = true;
  };

  const closePreferencesModal = () => {
    isPreferencesOpen.value = false;
  };

  applyThemeToDom(theme.value);

  return {
    theme,
    isDark,
    chatDensity,
    autoCollapseThought,
    ticketNotifyByUser,
    activeUsername,
    ticketNotifyPublic,
    isPreferencesOpen,
    setTheme,
    toggleTheme,
    setChatDensity,
    setAutoCollapseThought,
    setTicketNotifyPublic,
    toggleTicketNotifyPublic,
    handleIdentityChange,
    openPreferencesModal,
    closePreferencesModal,
  };
});
