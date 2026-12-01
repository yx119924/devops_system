<template>
  <div class="lobster-jump">
    <div class="lobster-card">
      <div class="lobster-title">龙虾系统</div>

      <p class="lobster-desc">
        正在以 <strong>{{ username || '当前账号' }}</strong> 的身份打开「研测运协同系统」。
      </p>

      <p class="lobster-hint">
        如果新窗口没有自动出现，请点下面的按钮 —— 浏览器通常会拦截“页面加载时自动弹窗”。
      </p>

      <div class="lobster-actions">
        <el-button type="primary" :disabled="!url" :loading="loading" @click="open">
          打开龙虾系统
        </el-button>
        <el-button :loading="loading" @click="load">重新获取地址</el-button>
        <el-button @click="diagnose">环境诊断</el-button>
      </div>

      <el-alert
        v-if="error"
        class="lobster-alert"
        type="error"
        show-icon
        :closable="false"
        :title="error"
      />

      <p v-if="url" class="lobster-url" :title="maskedUrl">{{ maskedUrl }}</p>
    </div>
  </div>
</template>

<script setup lang="ts" name="lobsterJump">
import { computed, onMounted, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { DiagnoseLobster, GetLobsterJump } from './api';

const url = ref('');
const username = ref('');
const loading = ref(false);
const error = ref('');

/** 地址里带密钥，界面上只显示到主机名，避免被截图抄走 */
const maskedUrl = computed(() => {
  if (!url.value) return '';
  try {
    const u = new URL(url.value);
    return `${u.origin}${u.pathname}?…（参数已隐藏）`;
  } catch {
    return '…';
  }
});

async function load() {
  loading.value = true;
  error.value = '';
  try {
    const res: any = await GetLobsterJump();
    if (res?.code === 2000 && res?.data?.url) {
      url.value = res.data.url;
      username.value = res.data.username || '';
      // 页面加载时尝试自动打开；被拦截也不报错，用户点按钮即可
      window.open(url.value, '_blank', 'noopener,noreferrer');
      ElMessage.success('已尝试打开新窗口');
    } else {
      url.value = '';
      error.value = res?.msg || '后端未返回跳转地址';
    }
  } catch {
    url.value = '';
    error.value = '获取跳转地址失败，请检查后端服务是否正常';
  } finally {
    loading.value = false;
  }
}

function open() {
  if (!url.value) return;
  window.open(url.value, '_blank', 'noopener,noreferrer');
}

async function diagnose() {
  try {
    const res: any = await DiagnoseLobster();
    if (res?.code === 2000) {
      const d = res.data || {};
      ElMessage.success(
        `地址 ${d.baseUrl || '(空)'}｜登录页 ${d.loginPage || '(默认)'}｜密钥 ${
          d.secretConfigured ? '已配置 ' + d.secretMasked : '未配置'
        }`
      );
    } else {
      ElMessage.error(res?.msg || '诊断失败');
    }
  } catch {
    ElMessage.error('诊断请求异常');
  }
}

onMounted(load);
</script>

<style scoped>
.lobster-jump {
  height: calc(100vh - 130px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  box-sizing: border-box;
}
.lobster-card {
  width: min(100%, 560px);
  padding: 32px 28px;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 12px;
  text-align: center;
}
.lobster-title {
  font-size: 18px;
  font-weight: 600;
  color: #303133;
}
.lobster-desc {
  margin: 14px 0 0;
  font-size: 14px;
  color: #606266;
  line-height: 1.7;
}
.lobster-hint {
  margin: 10px 0 0;
  font-size: 13px;
  color: #909399;
  line-height: 1.7;
}
.lobster-actions {
  margin-top: 22px;
  display: flex;
  gap: 10px;
  justify-content: center;
  flex-wrap: wrap;
}
.lobster-alert {
  margin-top: 18px;
}
.lobster-url {
  margin: 16px 0 0;
  font-size: 12px;
  color: #c0c4cc;
  word-break: break-all;
}
</style>
