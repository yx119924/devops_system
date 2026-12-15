<template>
  <div class="kvm-jump">
    <div class="kvm-card">
      <div class="kvm-title">KVM 管理</div>

      <p class="kvm-desc">
        正在以 <strong>{{ username || 'admin' }}</strong>（KVM 共享管理账号）的身份打开「KVM 管理系统」。
      </p>

      <p class="kvm-hint">
        如果新窗口没有自动出现，请点下面的按钮 —— 浏览器通常会拦截“页面加载时自动弹窗”。
      </p>

      <div class="kvm-actions">
        <el-button type="primary" :disabled="!url" :loading="loading" @click="open">
          打开 KVM 管理
        </el-button>
        <el-button :loading="loading" @click="load(true)">重新获取地址</el-button>
        <el-button @click="diagnose">环境诊断</el-button>
      </div>

      <el-alert
        v-if="error"
        class="kvm-alert"
        type="error"
        show-icon
        :closable="false"
        :title="error"
      />

      <p v-if="url" class="kvm-url" :title="maskedUrl">{{ maskedUrl }}</p>
    </div>
  </div>
</template>

<script setup lang="ts" name="kvmJump">
import { computed, onMounted, ref } from 'vue';
import { ElMessage } from 'element-plus';
import { DiagnoseKvm, GetKvmJump } from './api';

const url = ref('');
const username = ref('');
const loading = ref(false);
const error = ref('');

/** 地址里带登录令牌，界面上只显示到主机名，避免被截图抄走 */
const maskedUrl = computed(() => {
  if (!url.value) return '';
  try {
    const u = new URL(url.value);
    return `${u.origin}${u.pathname}#…（参数已隐藏）`;
  } catch {
    return '…';
  }
});

async function load(refresh = false) {
  loading.value = true;
  error.value = '';
  try {
    const res: any = await GetKvmJump(refresh);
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
    const res: any = await DiagnoseKvm();
    if (res?.code === 2000) {
      const d = res.data || {};
      ElMessage.success(
        `地址 ${d.baseUrl || '(空)'}｜账号 ${d.username || '(空)'}｜密码 ${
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

onMounted(() => load(false));
</script>

<style scoped>
.kvm-jump {
  height: calc(100vh - 130px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px;
  box-sizing: border-box;
}
.kvm-card {
  width: min(100%, 560px);
  padding: 32px 28px;
  background: #fff;
  border: 1px solid #ebeef5;
  border-radius: 12px;
  text-align: center;
}
.kvm-title {
  font-size: 18px;
  font-weight: 600;
  color: #303133;
}
.kvm-desc {
  margin: 14px 0 0;
  font-size: 14px;
  color: #606266;
  line-height: 1.7;
}
.kvm-hint {
  margin: 10px 0 0;
  font-size: 13px;
  color: #909399;
  line-height: 1.7;
}
.kvm-actions {
  margin-top: 22px;
  display: flex;
  gap: 10px;
  justify-content: center;
  flex-wrap: wrap;
}
.kvm-alert {
  margin-top: 18px;
}
.kvm-url {
  margin: 16px 0 0;
  font-size: 12px;
  color: #c0c4cc;
  word-break: break-all;
}
</style>
