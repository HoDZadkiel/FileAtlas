// @vitest-environment jsdom
// 登出後換成登入頁：分頁標題也要跟著換，不能留著上一頁的名稱。
import { expect, it } from 'vitest'
import { createApp } from 'vue'
import { t } from '@/i18n'
import LoginView from './LoginView.vue'

it('登入頁有自己的分頁標題', () => {
  document.title = '瀏覽 · FileAtlas'
  const app = createApp(LoginView)
  app.mount(document.createElement('div'))
  expect(document.title).toBe(`${t('ui.login.title')} · FileAtlas`)
  app.unmount()
})
