<template>
  <header class="h-14 bg-bg-main border-b border-border-subtle px-4 flex items-center justify-between shrink-0 select-none relative z-10 transition-colors duration-180">
    <!-- Offline Quiet Banner (Only displays if network disconnects) -->
    <div
      v-if="!isOnline"
      class="absolute top-0 left-0 right-0 h-7 bg-bg-surface border-b border-border-card text-text-secondary text-[11px] font-medium flex items-center justify-center gap-1.5 z-30 transition-opacity duration-180"
    >
      <WifiOff class="w-3.5 h-3.5 text-status-approval shrink-0" />
      <span>连接中断，正在自动重连</span>
    </div>

    <!-- Left Controls: Sidebar Toggle -->
    <div class="flex items-center gap-2">
      <button
        type="button"
        @click="$emit('toggleSidebar')"
        title="展开/收起导航"
        class="btn-pressable w-10 h-10 sm:w-8 sm:h-8 rounded-lg text-text-secondary hover:text-text-main hover:bg-bg-hover cursor-pointer flex items-center justify-center shrink-0"
      >
        <Menu class="w-4 h-4" />
      </button>
    </div>

    <!-- Center Session Title -->
    <div class="hidden md:flex items-center text-xs text-text-secondary max-w-sm truncate">
      <span class="truncate font-medium">{{ activeSessionTitle || '企业数字员工' }}</span>
    </div>

    <!-- Right Quick Actions: Theme Toggle, New Chat & Role Switcher -->
    <div class="flex items-center gap-2">
      <button
        type="button"
        @click="toggleTheme"
        :title="isDark ? '切换至日间模式' : '切换至夜间模式'"
        class="btn-pressable w-8 h-8 rounded-lg bg-bg-card hover:bg-bg-hover border border-border-card flex items-center justify-center text-text-secondary hover:text-text-main cursor-pointer"
      >
        <Sun v-if="isDark" class="w-4 h-4" />
        <Moon v-else class="w-4 h-4" />
      </button>

      <button
        type="button"
        @click="chatStore.createSession()"
        title="新建对话"
        class="btn-pressable hidden sm:inline-flex items-center gap-1.5 px-2.5 h-8 rounded-lg bg-bg-card hover:bg-bg-hover border border-border-card text-xs font-medium text-text-main cursor-pointer"
      >
        <Plus class="w-3.5 h-3.5" />
        <span>新对话</span>
      </button>

      <RoleSwitcherPopover />
    </div>
  </header>
</template>

<script setup>
import { computed } from 'vue';
import {
  Menu,
  WifiOff,
  Plus,
  Sun,
  Moon,
} from 'lucide-vue-next';
import { useChatStore } from '../../stores/chatStore';
import { usePreferencesStore } from '../../stores/preferencesStore';
import RoleSwitcherPopover from './RoleSwitcherPopover.vue';

defineProps({
  activeSessionTitle: {
    type: String,
    default: '',
  },
  sidebarCollapsed: {
    type: Boolean,
    default: false,
  },
});

defineEmits(['toggleSidebar']);

const chatStore = useChatStore();
const preferencesStore = usePreferencesStore();
const isOnline = computed(() => chatStore.isOnline);
const isDark = computed(() => preferencesStore.isDark);

const toggleTheme = () => {
  preferencesStore.toggleTheme();
};
</script>
