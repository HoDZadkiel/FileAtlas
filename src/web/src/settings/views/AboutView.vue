<script setup lang="ts">
// 關於：FileAtlas 是什麼、目前的版本、作者與授權。版本由後端回報，不寫在前端。
import { ref } from 'vue'
import ErrorState from '@/components/ErrorState.vue'
import Icon from '@/components/Icon.vue'
import LoadingBlock from '@/components/LoadingBlock.vue'
import Msg from '@/components/Msg.vue'
import { useLoader } from '@/composables/useLoader'
import { t } from '@/i18n'
import { api, type UpdateState } from '../api'

const tick = ref(0)
const { data, error, reload } = useLoader(tick, () => api.get<UpdateState>('/update'))
const openError = ref<string | null>(null)

async function openProject(): Promise<void> {
  openError.value = null
  try {
    await api.post('/open-project')
  } catch (err) {
    openError.value = err instanceof Error ? err.message : String(err)
  }
}

const POINTS = ['app.about.point.index', 'app.about.point.plan', 'app.about.point.local']
</script>

<template>
  <div class="page-head">
    <div>
      <h1>{{ t('app.nav.about') }}</h1>
      <p class="sub">{{ t('app.about.intro') }}</p>
    </div>
  </div>

  <ErrorState v-if="error" :message="error" @retry="reload" />

  <section class="card" aria-labelledby="about-name">
    <div class="card-head row"><img class="brand-mark" src="@/assets/icon-small.svg" alt="" /><h2 id="about-name">FileAtlas</h2></div>
    <div class="card-body stack-sm">
      <ul class="steps">
        <li v-for="p in POINTS" :key="p">{{ t(p) }}</li>
      </ul>
      <p>{{ t('app.about.trial') }}</p>
    </div>
  </section>

  <section class="card" aria-labelledby="about-info">
    <div class="card-head"><h2 id="about-info">{{ t('app.about.info') }}</h2></div>
    <div class="card-body stack-sm">
      <LoadingBlock v-if="!data && !error" :lines="2" />
      <dl v-else class="dl">
        <template v-if="data"><dt>{{ t('app.about.version') }}</dt><dd><strong>{{ data.current }}</strong></dd></template>
        <dt>{{ t('app.about.author') }}</dt><dd>HoDZadkiel</dd>
        <dt>{{ t('app.about.license') }}</dt><dd>Apache License 2.0</dd>
        <dt>{{ t('app.about.project') }}</dt><dd class="mono">https://github.com/HoDZadkiel/FileAtlas</dd>
      </dl>
      <p class="small muted">{{ t('app.about.warranty') }}</p>
      <p class="small"><Msg k="app.about.update"><template #settings="{ text }"><RouterLink :to="{ name: 'settings' }">{{ text }}</RouterLink></template></Msg></p>
      <div v-if="openError" class="alert alert-danger" role="alert"><Icon name="alert" :size="16" /><span>{{ openError }}</span></div>
    </div>
    <div class="card-foot form-actions">
      <button type="button" class="btn btn-secondary" @click="openProject">{{ t('app.about.open') }}</button>
    </div>
  </section>
</template>
