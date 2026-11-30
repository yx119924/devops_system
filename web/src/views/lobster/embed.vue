<template>
  <div class="lobster-page">
    <div class="lobster-toolbar">
      <span class="lobster-title">{{ pageTitle }}</span>

      <el-tag v-if="mode === 'sso'" type="success" size="small" effect="plain">免密登录</el-tag>
      <el-tag v-else type="info" size="small" effect="plain">需登录一次（7 天有效）</el-tag>

      <span v-if="reason" class="lobster-reason">{{ reason }}</span>

      <div class="lobster-actions">
        <el-button size="small" :loading="loading" @click="reload">刷新</el-button>
        <el-button size="small" :disabled="!src" @click="openNew">新窗口打开</el-button>
        <el-button size="small" @click="diagnose">环境诊断</el-button>
      </div>
    </div>

    <el-alert
      v-if="isPlaceholder"
      class="lobster-alert"
      type="warning"
      show-icon
      :closable="false"
      title="目标页还是占位地址"
      description="请把 web/src/views/lobster/config.ts 里对应菜单的 target 改成对方系统的实际 hash 路径（形如 /layout/xxx）。"
    />

    <el-alert v-if="error" class="lobster-alert" type="error" show-icon :closable="false" :title="error" />

    <div class="lobster-body">
      <iframe
        v-if="src"
        :src="src"
        class="lobster-frame"
        referrerpolicy="no-referrer"
        allowfullscreen
      />
      <el-empty v-else :description="loading ? '正在获取访问地址…' : '暂无可用地址'" :image-size="110" />
    </div>
  </div>
</template>

<script setup lang="ts" name="lobsterEmbed">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { ElMessage } from 'element-plus';
import { DiagnoseLobster, GetLobsterFrame } from './api';
import { LOBSTER_BASE_URL, resolveLobsterPage } from './config';

const PLACEHOLDER_TARGET = '/layout/dashboard';

const route = useRoute();
const src = ref('');
const mode = ref<'sso' | 'login'>('login');
const reason = ref('');
const loading = ref(false);
const error = ref('');

const page = computed(() => resolveLobsterPage(route.path));
const pageTitle = computed(() => page.value?.title || '龙虾系统');
const isPlaceholder = computed(() => !!page.value && page.value.target === PLACEHOLDER_TARGET);

/** 兜底地址：后端拿不到时直接连目标页，未登录由对方自己的守卫处理 */
function fallbackUrl(target: string) {
  return `${LOBSTER_BASE_URL}/#${target}`;
}

async function load() {
  const p = page.value;
  if (!p) {
    src.value = '';
    error.value = `当前路由 ${route.path} 未在 views/lobster/config.ts 中登记，无法确定目标页`;
    return;
  }

  loading.value = true;
  error.value = '';
  src.value = '';

  try {
    const res: any = await GetLobsterFrame(p.target);
    if (res?.code === 2000 && res?.data?.url) {
      src.value = res.data.url;
      mode.value = res.data.mode === 'sso' ? 'sso' : 'login';
      reason.value = res.data.mode === 'sso' ? '' : res.data.reason || '';
    } else {
      src.value = fallbackUrl(p.target);
      mode.value = 'login';
      reason.value = res?.msg || '后端未返回地址，已直连';
    }
  } catch (e: any) {
    src.value = fallbackUrl(p.target);
    mode.value = 'login';
    reason.value = '接口异常，已直连目标页';
  } finally {
    loading.value = false;
  }
}

/** 刷新：先清空再赋值，否则同一个 URL 浏览器不会重新加载 */
function reload() {
  src.value = '';
  window.setTimeout(load, 30);
}

function openNew() {
  if (src.value) window.open(src.value, '_blank', 'noopener,noreferrer');
}

async function diagnose() {
  try {
    const res: any = await DiagnoseLobster();
    if (res?.code === 2000) {
      const d = res.data || {};
      ElMessage.success(
        `地址 ${d.baseUrl}｜免密 ${d.ssoMode ? '已开启' : '未开启'}｜密钥 ${d.secretConfigured ? '已配置 ' + d.secretMasked : '未配置'}`
      );
    } else {
      ElMessage.error(res?.msg || '诊断失败');
    }
  } catch (e: any) {
    ElMessage.error('诊断请求异常');
  }
}

watch(() => route.path, load);
onMounted(load);
</script>

<style scoped>
.lobster-page {
  height: calc(100vh - 130px);
  display: flex;
  flex-direction: column;
  padding: 16px;
  box-sizing: border-box;
}
.lobster-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 16px;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 10px;
  margin-bottom: 12px;
  flex-wrap: wrap;
}
.lobster-title {
  font-size: 15px;
  font-weight: 600;
  color: #303133;
  margin-right: 4px;
}
.lobster-reason {
  font-size: 12px;
  color: #909399;
  max-width: 460px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lobster-actions {
  margin-left: auto;
  display: flex;
  gap: 8px;
}
.lobster-alert {
  margin-bottom: 12px;
}
.lobster-body {
  flex: 1;
  min-height: 0;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 10px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
}
.lobster-frame {
  width: 100%;
  height: 100%;
  border: none;
}
</style>
