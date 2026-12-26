<script setup lang="ts">
// 比對檔案的規則清單：自動標籤（withTag）與可被取代的檔案共用。整列空白的規則儲存時會略過。
import Icon from '@/components/Icon.vue'
import { t } from '@/i18n'
import { emptyRule, type RuleForm } from '../options'

defineProps<{ id: string; legend: string; withTag?: boolean }>()
const rules = defineModel<RuleForm[]>({ required: true })
</script>

<template>
  <fieldset class="stack-sm">
    <legend class="label">{{ legend }}</legend>
    <div v-for="(rule, i) in rules" :key="i" class="rule stack-sm" role="group" :aria-label="t('app.rules.rule', { n: i + 1 })">
      <div class="row rule-head">
        <span class="small muted">{{ t('app.rules.rule', { n: i + 1 }) }}</span>
        <button type="button" class="btn btn-ghost btn-sm" @click="rules.splice(i, 1)"><Icon name="x" :size="14" />{{ t('app.rules.remove') }}</button>
      </div>
      <div class="form-grid">
        <div v-if="withTag" class="field">
          <label :for="`${id}-tag-${i}`">{{ t('app.rules.tag') }}</label>
          <input :id="`${id}-tag-${i}`" v-model="rule.tag" class="input" maxlength="64" autocomplete="off" />
        </div>
        <div class="field">
          <label :for="`${id}-ext-${i}`">{{ t('app.rules.ext') }}</label>
          <input :id="`${id}-ext-${i}`" v-model="rule.ext" class="input" placeholder="jpg, png" autocomplete="off" spellcheck="false" />
        </div>
        <div class="field">
          <label :for="`${id}-mime-${i}`">{{ t('app.rules.mime') }}</label>
          <input :id="`${id}-mime-${i}`" v-model="rule.mime" class="input" placeholder="image/*" autocomplete="off" spellcheck="false" />
        </div>
      </div>
      <div class="field">
        <label :for="`${id}-glob-${i}`">{{ t('app.rules.glob') }}</label>
        <textarea :id="`${id}-glob-${i}`" v-model="rule.glob" class="input" rows="2" placeholder="**/export/**" spellcheck="false" />
      </div>
    </div>
    <div><button type="button" class="btn btn-secondary btn-sm" @click="rules.push(emptyRule())">{{ t('app.rules.add') }}</button></div>
  </fieldset>
</template>
