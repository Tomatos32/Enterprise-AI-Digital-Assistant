<template>
  <div
    class="login-page h-screen w-full overflow-x-hidden overflow-y-auto relative"
    style="background:#06060f"
  >
    <!-- Fixed Full-Viewport WebGL Fluid Backdrop -->
    <div class="fixed inset-0 z-0 pointer-events-none" aria-hidden="true">
      <DarkVeil
        :hue-shift="0"
        :noise-intensity="0"
        :scanline-intensity="0"
        :speed="0.5"
        :scanline-frequency="0"
        :warp-amount="0"
        :resolution-scale="1"
      />
    </div>

    <!-- Subtle Floating Workspace Theme Toggle (Syncs Main Workspace Light/Dark Preference) -->
    <button
      type="button"
      @click="toggleTheme"
      :title="isDark ? '切换工作台为日间模式' : '切换工作台为夜间模式'"
      :aria-label="isDark ? '切换工作台为日间模式' : '切换工作台为夜间模式'"
      class="fixed top-4 right-4 sm:top-6 sm:right-6 z-20 w-9 h-9 rounded-full bg-white/10 hover:bg-white/15 border border-white/15 backdrop-blur-md text-white/80 hover:text-white flex items-center justify-center transition-all duration-200 cursor-pointer"
    >
      <Sun v-if="isDark" class="w-4 h-4" />
      <Moon v-else class="w-4 h-4" />
    </button>

    <!-- Scroll-Safe Centered Viewport Container -->
    <div class="min-h-full w-full flex items-center justify-center p-4 sm:p-6 relative z-10">
      <div class="login-card flex w-full max-w-5xl rounded-3xl shadow-2xl min-h-[600px] backdrop-blur-sm relative transition-all duration-500">
        <!-- Left Side: Brand Emblem & Three-Language Staggered Decrypted Taglines -->
        <div class="hidden md:flex w-1/2 relative flex-col items-center justify-center overflow-hidden px-12 py-14 left-panel">
          <!-- Inner Glow -->
          <div class="absolute inset-0 bg-gradient-to-br from-[#0052D4]/25 via-[#090979]/15 to-transparent pointer-events-none" />

          <!-- Brand Logo: Top-Left Corner (Enterprise AI Digital Assistant) -->
          <div class="absolute top-7 left-8 z-20 select-none flex items-center gap-3">
            <svg
              width="40"
              height="40"
              viewBox="0 0 40 40"
              fill="none"
              xmlns="http://www.w3.org/2000/svg"
              aria-hidden="true"
              class="shrink-0 drop-shadow-[0_4px_14px_rgba(0,82,212,0.45)]"
            >
              <rect width="40" height="40" rx="12" fill="url(#ea_brand_bg)" fill-opacity="0.92" />
              <rect
                x="0.75"
                y="0.75"
                width="38.5"
                height="38.5"
                rx="11.25"
                stroke="white"
                stroke-opacity="0.2"
                stroke-width="1.5"
              />
              <path
                d="M20 9.5L22.6 17.4L30.5 20L22.6 22.6L20 30.5L17.4 22.6L9.5 20L17.4 17.4L20 9.5Z"
                fill="white"
              />
              <circle cx="29.5" cy="10.5" r="2" fill="#93C5FD" />
              <defs>
                <linearGradient id="ea_brand_bg" x1="0" y1="0" x2="40" y2="40" gradientUnits="userSpaceOnUse">
                  <stop stop-color="#0052D4" />
                  <stop offset="1" stop-color="#090979" />
                </linearGradient>
              </defs>
            </svg>
            <div>
              <div class="text-sm font-semibold tracking-wide text-white/95 leading-tight">
                企业数字员工
              </div>
              <div class="text-[11px] font-light tracking-wider text-blue-200/60">
                Enterprise AI Assistant
              </div>
            </div>
          </div>

          <div class="relative z-10 w-full space-y-6">
            <!-- 标语 1（主） -->
            <div class="tagline-row">
              <p class="tagline-text text-white/90 text-2xl font-bold tracking-wide select-none">
                <DecryptedText
                  text="智启企业协作每一刻"
                  :speed="110"
                  :max-iterations="14"
                  :sequential="true"
                  reveal-direction="start"
                  animate-on="view"
                  :repeat="true"
                  :repeat-delay="5000"
                  class-name="text-white/90"
                  encrypted-class-name="text-blue-300/30"
                />
              </p>
            </div>

            <!-- 分隔线 -->
            <div class="w-8 h-px bg-white/15" />

            <!-- 标语 2（副） -->
            <div class="tagline-row">
              <p class="tagline-text text-white/55 text-lg font-light tracking-wider select-none">
                <DecryptedText
                  text="Empower every enterprise workflow"
                  :speed="85"
                  :max-iterations="10"
                  :sequential="true"
                  reveal-direction="start"
                  animate-on="view"
                  :repeat="true"
                  :repeat-delay="6000"
                  class-name="text-white/55"
                  encrypted-class-name="text-blue-400/20"
                />
              </p>
            </div>

            <!-- 分隔线 -->
            <div class="w-8 h-px bg-white/15" />

            <!-- 标语 3（装饰） -->
            <div class="tagline-row">
              <p class="tagline-text text-white/35 text-base font-extralight tracking-widest select-none italic">
                <DecryptedText
                  text="Potenzia ogni flusso aziendale"
                  :speed="70"
                  :max-iterations="8"
                  :sequential="true"
                  reveal-direction="start"
                  animate-on="view"
                  :repeat="true"
                  :repeat-delay="7000"
                  class-name="text-white/35"
                  encrypted-class-name="text-blue-500/15"
                />
              </p>
            </div>
          </div>
        </div>

        <!-- Right Side: Login/Register Form (Glassmorphism) -->
        <div class="w-full md:w-1/2 p-8 sm:p-12 flex flex-col justify-center bg-white/10 backdrop-blur-xl relative z-10 overflow-y-auto rounded-3xl md:rounded-l-none md:rounded-r-3xl">
          <div class="max-w-xs mx-auto w-full transition-all duration-500 relative">
            <div class="mb-8">
              <h2 class="text-2xl font-bold text-white mb-2 transition-all">
                {{ isLogin ? '欢迎回来！' : '创建新账户' }}
              </h2>
              <p class="text-gray-300 text-sm transition-all">
                {{ isLogin ? '企业数字员工工作台' : '注册普通员工企业账号' }}
              </p>
            </div>

            <!-- Inline Glassmorphism Feedback Banner -->
            <transition name="banner-slide">
              <div
                v-if="activeBanner"
                role="alert"
                class="mb-5 px-4 py-2.5 rounded-2xl border backdrop-blur-md text-xs flex items-start gap-2.5"
                :class="bannerClasses"
              >
                <CheckCircle2
                  v-if="activeBanner.type === 'success'"
                  class="w-4 h-4 text-emerald-300 shrink-0 mt-0.5"
                />
                <AlertCircle
                  v-else
                  class="w-4 h-4 shrink-0 mt-0.5"
                  :class="activeBanner.type === 'error' ? 'text-red-300' : 'text-blue-300'"
                />
                <span class="leading-relaxed flex-1">{{ activeBanner.text }}</span>
              </div>
            </transition>

            <form @submit.prevent="handleAuth" class="space-y-5">
              <div>
                <div class="relative">
                  <input
                    v-model="form.username"
                    type="text"
                    class="w-full bg-white/5 border border-white/10 rounded-full px-5 py-3 pl-10 text-sm text-white outline-none focus:border-blue-400 focus:bg-white/10 transition-all placeholder-gray-400"
                    placeholder="用户名"
                    autocomplete="username"
                    required
                  />
                  <Mail class="absolute left-4 top-1/2 -translate-y-1/2 text-gray-400 w-4 h-4 pointer-events-none" />
                </div>
              </div>

              <div>
                <div class="relative">
                  <input
                    v-model="form.password"
                    type="password"
                    class="w-full bg-white/5 border border-white/10 rounded-full px-5 py-3 pl-10 text-sm text-white outline-none focus:border-blue-400 focus:bg-white/10 transition-all placeholder-gray-400"
                    placeholder="密码"
                    :autocomplete="isLogin ? 'current-password' : 'new-password'"
                    required
                    minlength="6"
                  />
                  <Lock class="absolute left-4 top-1/2 -translate-y-1/2 text-gray-400 w-4 h-4 pointer-events-none" />
                </div>
              </div>

              <!-- Confirm Password (Only for Register) -->
              <transition name="fade-slide">
                <div v-show="!isLogin" class="overflow-hidden">
                  <div class="relative">
                    <input
                      v-model="form.confirmPassword"
                      type="password"
                      class="w-full bg-white/5 border border-white/10 rounded-full px-5 py-3 pl-10 text-sm text-white outline-none focus:border-blue-400 focus:bg-white/10 transition-all placeholder-gray-400"
                      placeholder="确认密码"
                      autocomplete="new-password"
                      :required="!isLogin"
                      minlength="6"
                    />
                    <Lock class="absolute left-4 top-1/2 -translate-y-1/2 text-gray-400 w-4 h-4 pointer-events-none" />
                  </div>
                </div>
              </transition>

              <button
                type="submit"
                class="w-full py-3 bg-[#0052D4] hover:bg-[#0041a8] text-white font-bold rounded-full shadow-[0_4px_14px_0_rgba(0,82,212,0.39)] hover:shadow-[0_6px_20px_rgba(0,82,212,0.23)] transition-all transform hover:-translate-y-0.5 text-sm active:scale-95 disabled:opacity-60 disabled:cursor-not-allowed cursor-pointer"
                :disabled="isSubmitting"
              >
                <span v-if="isSubmitting" class="flex items-center justify-center">
                  <Loader2 class="animate-spin mr-2 w-4 h-4" />{{ isLogin ? '正在登录...' : '正在注册...' }}
                </span>
                <span v-else>{{ isLogin ? '登录' : '注册' }}</span>
              </button>

              <div class="flex justify-center items-center mt-6">
                <button
                  type="button"
                  @click="toggleMode"
                  class="text-xs text-blue-200 hover:text-white transition-colors cursor-pointer"
                >
                  {{ isLogin ? '没有帐户？去注册' : '已有帐户？去登录' }}
                </button>
              </div>
            </form>

            <!-- Collapsible Quick Demo Switcher Trigger -->
            <div
              v-if="groupedLoginIdentities.length > 0"
              class="flex justify-center items-center mt-5 pt-4 border-t border-white/10"
            >
              <button
                type="button"
                @click="openDemoSwitcher"
                :aria-expanded="showDemoSwitcher"
                class="inline-flex items-center gap-1.5 text-xs text-white/65 hover:text-white transition-colors cursor-pointer"
              >
                <Users class="w-3.5 h-3.5" />
                <span>演示账号快捷体验</span>
                <ChevronDown
                  class="w-3.5 h-3.5 transition-transform duration-200"
                  :class="showDemoSwitcher ? 'rotate-180' : ''"
                />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Collapsible Dark-Glass Quick Demo Identity Modal (Outside Radial Mask) -->
    <transition name="fade-fast">
      <div
        v-if="showDemoSwitcher"
        class="fixed inset-0 z-30 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm"
        role="dialog"
        aria-modal="true"
        aria-labelledby="demo-switcher-title"
        @click.self="closeDemoSwitcher"
      >
        <div class="w-full max-w-2xl max-h-[82vh] rounded-3xl bg-[#0b1024]/95 border border-white/15 shadow-2xl backdrop-blur-2xl flex flex-col overflow-hidden text-white">
          <div class="px-6 py-4 border-b border-white/10 flex items-center justify-between gap-3 shrink-0">
            <div class="flex items-center gap-2.5 min-w-0">
              <div class="w-8 h-8 rounded-full bg-[#0052D4]/25 border border-blue-400/30 flex items-center justify-center shrink-0">
                <Users class="w-4 h-4 text-blue-300" />
              </div>
              <div class="min-w-0">
                <h3 id="demo-switcher-title" class="text-sm font-semibold text-white truncate">
                  演示账号快捷体验
                </h3>
                <p class="text-[11px] text-white/60 truncate">
                  点击任意预设身份一键登录，免密体验多角色工作台
                </p>
              </div>
            </div>
            <button
              type="button"
              @click="closeDemoSwitcher"
              aria-label="关闭演示账号面板"
              class="w-8 h-8 rounded-full bg-white/5 hover:bg-white/15 border border-white/10 flex items-center justify-center text-white/70 hover:text-white transition-colors cursor-pointer shrink-0"
            >
              <X class="w-4 h-4" />
            </button>
          </div>

          <div class="p-5 sm:p-6 overflow-y-auto space-y-5">
            <div
              v-for="group in groupedLoginIdentities"
              :key="group.key"
              class="space-y-2.5"
            >
              <div class="flex items-center justify-between text-xs font-medium text-blue-200/75">
                <span>{{ group.displayLabel }}</span>
                <span class="px-2 py-0.5 rounded-full bg-white/5 border border-white/10 text-[10px] text-white/60">
                  {{ group.items.length }} 账号
                </span>
              </div>

              <div
                class="grid gap-2.5"
                :class="group.key === 'manager' ? 'grid-cols-1 sm:grid-cols-2 md:grid-cols-3' : 'grid-cols-1 sm:grid-cols-2'"
              >
                <button
                  v-for="identity in group.items"
                  :key="identity.username"
                  type="button"
                  :disabled="isSubmitting"
                  @click="handleQuickSwitch(identity.username)"
                  class="p-3 rounded-2xl border border-white/10 bg-white/5 hover:bg-white/10 hover:border-blue-400/50 text-left transition-all cursor-pointer group flex flex-col justify-between gap-2 disabled:opacity-50"
                >
                  <div class="flex items-center justify-between gap-2">
                    <div class="w-7 h-7 rounded-xl bg-[#0052D4]/25 border border-blue-400/25 text-blue-200 flex items-center justify-center shrink-0">
                      <component :is="getRoleIcon(identity.role)" class="w-3.5 h-3.5" />
                    </div>
                    <div class="flex items-center gap-1.5">
                      <span
                        v-if="identity.department_code"
                        class="px-1.5 py-0.5 rounded-md bg-white/5 border border-white/10 text-[10px] font-mono text-white/70"
                      >
                        {{ identity.department_code }}
                      </span>
                      <ArrowRight class="w-3.5 h-3.5 text-white/40 group-hover:text-blue-300 group-hover:translate-x-0.5 transition-all" />
                    </div>
                  </div>

                  <div class="min-w-0">
                    <div class="text-xs font-semibold text-white truncate">
                      {{ identity.display_name }}
                    </div>
                    <div class="text-[11px] text-blue-200/80 mt-0.5 truncate">
                      {{ identity.role_label }}
                    </div>
                    <div class="text-[10px] text-white/50 mt-0.5 truncate">
                      {{ identity.department }} · {{ identity.username }}
                    </div>
                  </div>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </transition>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue';
import { useRouter, useRoute } from 'vue-router';
import {
  Mail,
  Lock,
  Loader2,
  Sun,
  Moon,
  Users,
  ChevronDown,
  X,
  CheckCircle2,
  AlertCircle,
  ShieldCheck,
  Briefcase,
  User,
  ArrowRight,
} from 'lucide-vue-next';
import DarkVeil from '../components/ui/DarkVeil.vue';
import DecryptedText from '../components/ui/DecryptedText.vue';
import { useAuthStore } from '../stores/authStore';
import { usePreferencesStore } from '../stores/preferencesStore';

const authStore = useAuthStore();
const preferencesStore = usePreferencesStore();
const router = useRouter();
const route = useRoute();

const isLogin = ref(true);
const loading = ref(false);
const showDemoSwitcher = ref(false);
const errorMessage = ref('');
const successMessage = ref('');

const form = ref({
  username: '',
  password: '',
  confirmPassword: '',
});

const isDark = computed(() => preferencesStore.isDark);
const isSubmitting = computed(() => loading.value || authStore.isLoading);

const activeBanner = computed(() => {
  if (errorMessage.value) {
    return { type: 'error', text: errorMessage.value };
  }
  if (successMessage.value) {
    return { type: 'success', text: successMessage.value };
  }
  if (authStore.permissionNotice) {
    return { type: 'notice', text: authStore.permissionNotice };
  }
  return null;
});

const bannerClasses = computed(() => {
  if (!activeBanner.value) return '';
  if (activeBanner.value.type === 'error') {
    return 'bg-red-500/15 border-red-400/30 text-red-100';
  }
  if (activeBanner.value.type === 'success') {
    return 'bg-emerald-500/15 border-emerald-400/30 text-emerald-100';
  }
  return 'bg-blue-500/15 border-blue-400/30 text-blue-100';
});

const groupedLoginIdentities = computed(() =>
  authStore.groupedDemoIdentities.map((group) => ({
    ...group,
    displayLabel:
      group.key === 'manager' ? '业务部门主管 · 六大制度域' : group.label,
  }))
);

const toggleTheme = () => {
  preferencesStore.toggleTheme();
};

const openDemoSwitcher = () => {
  showDemoSwitcher.value = true;
};

const closeDemoSwitcher = () => {
  showDemoSwitcher.value = false;
};

const getRoleIcon = (role) => {
  if (role === 'admin') return ShieldCheck;
  if (role === 'manager') return Briefcase;
  return User;
};

const toggleMode = () => {
  isLogin.value = !isLogin.value;
  form.value.password = '';
  form.value.confirmPassword = '';
  errorMessage.value = '';
  successMessage.value = '';
};

const navigateAfterLogin = () => {
  const rawRedirect = typeof route.query.redirect === 'string' ? route.query.redirect : '';
  const isSafeInternal =
    rawRedirect.startsWith('/') && !rawRedirect.startsWith('//') && rawRedirect !== '/login';
  router.push(isSafeInternal ? rawRedirect : '/');
};

const handleAuth = async () => {
  errorMessage.value = '';
  successMessage.value = '';

  const trimmedUsername = form.value.username.trim();
  if (!isLogin.value) {
    if (trimmedUsername.length < 3 || trimmedUsername.length > 64) {
      errorMessage.value = '用户名长度需为 3 至 64 个字符';
      return;
    }
    if (!/^[A-Za-z0-9_.-]+$/.test(trimmedUsername)) {
      errorMessage.value = '用户名仅支持英文字母、数字及 _ . - 字符';
      return;
    }
    if (form.value.password.length < 6) {
      errorMessage.value = '密码长度至少为 6 个字符';
      return;
    }
    if (form.value.password !== form.value.confirmPassword) {
      errorMessage.value = '两次填写的密码不一致';
      return;
    }
  } else if (!trimmedUsername || !form.value.password) {
    errorMessage.value = '请输入用户名和密码';
    return;
  }

  loading.value = true;
  try {
    if (isLogin.value) {
      const res = await authStore.login(trimmedUsername, form.value.password);
      if (res.success) {
        successMessage.value = '登录成功';
        navigateAfterLogin();
      } else {
        errorMessage.value = res.error || '登录失败，请检查用户名或密码';
      }
    } else {
      const res = await authStore.register(trimmedUsername, form.value.password);
      if (res.success) {
        form.value.username = res.user?.username || trimmedUsername;
        form.value.password = '';
        form.value.confirmPassword = '';
        isLogin.value = true;
        successMessage.value = '注册完成，请登录';
      } else {
        errorMessage.value = res.error || '注册失败，请检查输入信息';
      }
    }
  } finally {
    loading.value = false;
  }
};

const handleQuickSwitch = async (targetUsername) => {
  errorMessage.value = '';
  successMessage.value = '';
  const res = await authStore.switchRole(targetUsername);
  if (res.success) {
    closeDemoSwitcher();
    navigateAfterLogin();
  } else {
    errorMessage.value = res.error || '身份切换失败，请检查服务状态';
    closeDemoSwitcher();
  }
};

const handleKeydown = (e) => {
  if (e.key === 'Escape' && showDemoSwitcher.value) {
    closeDemoSwitcher();
  }
};

onMounted(() => {
  authStore.fetchDemoIdentities();
  window.addEventListener('keydown', handleKeydown);
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleKeydown);
});
</script>

<style scoped>
.login-page {
  font-family: 'Poppins', 'Inter', system-ui, sans-serif;
}

/* 边缘羽化：让卡片四周渐变透明，融入 WebGL 背景 */
.login-card {
  -webkit-mask-image: radial-gradient(
    ellipse 88% 88% at 50% 50%,
    black 55%,
    transparent 100%
  );
  mask-image: radial-gradient(
    ellipse 88% 88% at 50% 50%,
    black 55%,
    transparent 100%
  );
  overflow: visible;
}

/* 左侧面板圆角与溢出裁剪 */
.login-card > div:first-child {
  overflow: hidden;
  border-radius: 1.5rem 0 0 1.5rem;
}

.tagline-row {
  display: flex;
  align-items: baseline;
  gap: 0.75rem;
}

/* 注册确认密码框展开/收起过渡 */
.fade-slide-enter-active,
.fade-slide-leave-active {
  transition: all 0.4s cubic-bezier(0.4, 0, 0.2, 1);
  max-height: 100px;
}

.fade-slide-enter-from,
.fade-slide-leave-to {
  opacity: 0;
  max-height: 0;
  transform: translateY(-10px);
  margin-top: 0 !important;
}
</style>
