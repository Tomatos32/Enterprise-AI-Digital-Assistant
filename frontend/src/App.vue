<template>
  <!-- Full-Bleed Auth Layout (/login) -->
  <div v-if="isBlankLayout" class="min-h-screen w-screen bg-bg-main text-text-main font-sans antialiased">
    <router-view />
  </div>

  <!-- Standard Enterprise Copilot Studio Workspace Layout -->
  <div
    v-else
    class="h-screen w-screen overflow-hidden flex bg-bg-main text-text-main font-sans antialiased selection:bg-action-primary selection:text-action-primary-fg"
  >
    <!-- Desktop Collapsible Sidebar (Hidden on mobile < md) -->
    <Sidebar
      class="hidden md:flex"
      :is-collapsed="isSidebarCollapsed"
      @update:is-collapsed="val => isSidebarCollapsed = val"
      @new-session="handleNewSession"
      @select-session="handleSelectSession"
    />

    <!-- Mobile Off-Canvas Drawer (< md) -->
    <MobileDrawer
      v-model="isMobileDrawerOpen"
      @new-session="handleNewSession"
      @select-session="handleSelectSession"
    />

    <!-- Main Workspace Area -->
    <div class="flex-1 flex flex-col h-full overflow-hidden min-w-0">
      <!-- Lightweight Header -->
      <Header
        :active-session-title="chatStore.activeSession?.title || '企业数字员工'"
        :sidebar-collapsed="isSidebarCollapsed"
        @toggle-sidebar="handleToggleSidebar"
      />

      <!-- Global RBAC Permission Notice Banner -->
      <transition name="banner-slide">
        <div
          v-if="authStore.permissionNotice"
          class="mx-4 sm:mx-6 mt-3 px-3.5 py-2.5 rounded-lg bg-bg-card border border-border-card text-text-main text-xs flex items-center justify-between gap-3 shrink-0"
        >
          <div class="flex items-center gap-2 min-w-0">
            <Lock class="w-3.5 h-3.5 text-text-secondary shrink-0" />
            <span class="leading-relaxed">{{ authStore.permissionNotice }}</span>
          </div>
          <button
            type="button"
            @click="authStore.clearPermissionNotice()"
            title="关闭提示"
            class="btn-pressable p-1 rounded-md hover:bg-bg-hover text-text-muted hover:text-text-main cursor-pointer shrink-0"
          >
            <X class="w-3.5 h-3.5" />
          </button>
        </div>
      </transition>

      <!-- Content Router View -->
      <main class="flex-1 overflow-hidden relative flex flex-col">
        <router-view v-slot="{ Component }">
          <transition name="fade-fast" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </div>

    <!-- Personal Appearance & Display Preferences Modal (Role-Layered Entry) -->
    <UserPreferencesModal />

    <!-- Global Public Ticket Notification Overlay (Strictly hidden when muted) -->
    <div
      v-if="
        authStore.isAuthenticated &&
        !isBlankLayout &&
        preferencesStore.ticketNotifyPublic &&
        (visibleUnreadNotifications.length > 0 || ticketStore.activeToastNotification)
      "
      class="fixed right-4 sm:right-6 bottom-4 sm:bottom-6 z-[80] flex flex-col items-end gap-2.5 pointer-events-none w-[min(360px,calc(100vw-2rem))]"
      aria-label="工单实时通知"
    >
      <!-- SwipeRow Unread Notification Stack -->
      <div
        v-if="visibleUnreadNotifications.length > 0"
        class="w-full space-y-1.5 pointer-events-auto rounded-xl bg-bg-card/95 backdrop-blur-sm border border-border-card p-2 shadow-[0_8px_24px_rgba(0,0,0,0.14)]"
      >
        <div class="px-1.5 py-0.5 flex items-center justify-between text-[11px] text-text-muted">
          <span class="font-medium text-text-secondary">
            工单动态 · {{ ticketStore.unreadCount }} 条未读（左滑已读）
          </span>
          <button
            type="button"
            @click="ticketStore.clearAllNotifications()"
            class="text-[11px] text-text-muted hover:text-text-main cursor-pointer"
          >
            全部已读
          </button>
        </div>

        <div class="space-y-1.5">
          <SwipeRow
            v-for="item in visibleUnreadNotifications"
            :key="item.id"
            :height="56"
            :radius="10"
            :action-width="76"
            direction="left"
            theme="auto"
            :actions="swipeRowActions"
            :label="`工单 ${item.ticketId} 通知`"
            @commit="ticketStore.markNotificationRead(item.id)"
          >
            <div
              role="button"
              tabindex="0"
              @click="openNotificationTicket(item)"
              @keydown.enter.prevent="openNotificationTicket(item)"
              class="flex-1 min-w-0 flex items-center justify-between gap-2 text-left cursor-pointer outline-none"
            >
              <div class="min-w-0 space-y-0.5">
                <div class="flex items-center gap-1.5 min-w-0">
                  <span class="w-1.5 h-1.5 rounded-full bg-status-approval shrink-0"></span>
                  <span class="text-xs font-medium text-text-main truncate">{{ item.title }}</span>
                </div>
                <div class="text-[11px] text-text-secondary truncate">{{ item.summary }}</div>
              </div>
              <ChevronRight class="w-3.5 h-3.5 text-text-muted shrink-0" />
            </div>
          </SwipeRow>
        </div>
      </div>

      <!-- SwipeToast Active Notification Banner -->
      <SwipeToast
        v-if="ticketStore.activeToastNotification"
        :key="ticketStore.activeToastNotification.id"
        :open="true"
        :inline="true"
        :width="360"
        :duration="5000"
        fuse="bottom"
        :close-button="true"
        theme="auto"
        :title="ticketStore.activeToastNotification.title"
        :description="ticketStore.activeToastNotification.summary"
        action-label="查看工单"
        @action="openNotificationTicket(ticketStore.activeToastNotification)"
        @close="ticketStore.dismissToast()"
      >
        <template #icon>
          <BellRing class="w-4 h-4 text-text-main" />
        </template>
      </SwipeToast>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, watch, onMounted, onUnmounted, markRaw } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { Lock, X, BellRing, Check, ChevronRight } from 'lucide-vue-next';
import Sidebar from './components/layout/Sidebar.vue';
import MobileDrawer from './components/layout/MobileDrawer.vue';
import Header from './components/layout/Header.vue';
import UserPreferencesModal from './components/layout/UserPreferencesModal.vue';
import SwipeToast from './components/ui/SwipeToast.vue';
import SwipeRow from './components/ui/SwipeRow.vue';
import { useChatStore } from './stores/chatStore';
import { useAuthStore } from './stores/authStore';
import { useApprovalStore } from './stores/approvalStore';
import { useTicketStore } from './stores/ticketStore';
import { usePreferencesStore } from './stores/preferencesStore';

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();
const chatStore = useChatStore();
const approvalStore = useApprovalStore();
const ticketStore = useTicketStore();
const preferencesStore = usePreferencesStore();

const isSidebarCollapsed = ref(false);
const isMobileDrawerOpen = ref(false);

const isBlankLayout = computed(() => route.meta?.layout === 'blank');
const visibleUnreadNotifications = computed(() => ticketStore.unreadNotifications.slice(0, 3));
const swipeRowActions = [{ id: 'read', label: '标为已读', icon: markRaw(Check), dismiss: true }];

let ticketPollTimer = null;

const runTicketPoll = (silentBaseline = false) => {
  if (!authStore.isAuthenticated) return;
  ticketStore.pollTicketUpdates({ silentBaseline });
};

const handleVisibilityChange = () => {
  if (typeof document !== 'undefined' && !document.hidden && authStore.isAuthenticated) {
    runTicketPoll(false);
  }
};

const openNotificationTicket = (notif) => {
  if (!notif?.ticketId) return;
  ticketStore.markNotificationRead(notif.id);
  ticketStore.dismissToast();
  router.push({ path: '/tickets', query: { ticket_id: notif.ticketId } });
};

watch(
  () => authStore.isAuthenticated,
  (authed) => {
    if (authStore.initialized && !authed && route.meta?.requiresAuth) {
      router.replace({ path: '/login', query: { redirect: route.fullPath } });
    } else if (authed) {
      runTicketPoll(true);
    }
  }
);

watch(
  () => authStore.currentUsername,
  async (newUser, oldUser) => {
    if (newUser === oldUser) return;
    preferencesStore.handleIdentityChange(newUser);
    await Promise.all([
      approvalStore.handleIdentityChange(),
      ticketStore.handleIdentityChange(),
      chatStore.handleIdentityChange(),
    ]);
    if (authStore.isAuthenticated) {
      await ticketStore.pollTicketUpdates({ silentBaseline: true });
    }
  },
  { immediate: true }
);

onMounted(() => {
  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', handleVisibilityChange);
  }
  ticketPollTimer = setInterval(() => {
    runTicketPoll(false);
  }, 20000);
  if (authStore.isAuthenticated) {
    runTicketPoll(true);
  }
});

onUnmounted(() => {
  if (ticketPollTimer) {
    clearInterval(ticketPollTimer);
    ticketPollTimer = null;
  }
  if (typeof document !== 'undefined') {
    document.removeEventListener('visibilitychange', handleVisibilityChange);
  }
});

const handleToggleSidebar = () => {
  if (typeof window !== 'undefined' && window.innerWidth < 768) {
    isMobileDrawerOpen.value = !isMobileDrawerOpen.value;
  } else {
    isSidebarCollapsed.value = !isSidebarCollapsed.value;
  }
};

const handleNewSession = () => {};
const handleSelectSession = () => {};
</script>
