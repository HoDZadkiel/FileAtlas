import './opened'
import { createApp } from 'vue'
import App from './App.vue'
import { startI18n } from './i18n'
import { pickLanguage } from './language'
import { router } from './router'
import './styles/app.css'

await startI18n(['common', 'ui'], pickLanguage)
createApp(App).use(router).mount('#app')
