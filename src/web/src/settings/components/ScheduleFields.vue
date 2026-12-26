<script setup lang="ts">
// 排程欄位：每天／每週＋時間，其他寫法直接編輯 cron。增量與全量掃描共用。
import { t } from '@/i18n'
import { WEEKDAYS, type Schedule } from '../schedule'

defineProps<{ id: string }>()
const schedule = defineModel<Schedule>({ required: true })
</script>

<template>
  <div class="form-grid">
    <div class="field">
      <label :for="`${id}-kind`">{{ t('app.folderForm.frequency') }}</label>
      <select :id="`${id}-kind`" v-model="schedule.kind" class="select">
        <option value="daily">{{ t('app.folderForm.daily') }}</option>
        <option value="weekly">{{ t('app.folderForm.weekly') }}</option>
        <option value="custom">{{ t('app.folderForm.custom') }}</option>
      </select>
    </div>
    <div v-if="schedule.kind === 'weekly'" class="field">
      <label :for="`${id}-day`">{{ t('app.folderForm.weekday') }}</label>
      <select :id="`${id}-day`" v-model="schedule.day" class="select">
        <option v-for="day in WEEKDAYS" :key="day" :value="day">{{ t(`app.weekday.${day}`) }}</option>
      </select>
    </div>
    <div v-if="schedule.kind !== 'custom'" class="field">
      <label :for="`${id}-time`">{{ t('app.folderForm.time') }}</label>
      <input :id="`${id}-time`" v-model="schedule.time" type="time" class="input" required />
    </div>
    <div v-else class="field">
      <label :for="`${id}-cron`">cron</label>
      <input :id="`${id}-cron`" v-model="schedule.raw" class="input" required autocomplete="off" spellcheck="false" />
      <span class="help">{{ t('app.folderForm.cronHelp') }}</span>
    </div>
  </div>
</template>
