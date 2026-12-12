import { defineConfigWithVueTs, vueTsConfigs } from '@vue/eslint-config-typescript'
import pluginVue from 'eslint-plugin-vue'

export default defineConfigWithVueTs(
  { ignores: ['node_modules/**', 'dist/**'] },
  pluginVue.configs['flat/recommended'],
  vueTsConfigs.recommended,
  {
    rules: {
      // D31：伺服器資料一律以文字插值顯示
      'vue/no-v-html': 'error',
      'no-restricted-syntax': [
        'error',
        { selector: "MemberExpression[property.name='innerHTML']", message: '不得使用 innerHTML' },
        { selector: "MemberExpression[property.name='outerHTML']", message: '不得使用 outerHTML' },
        { selector: "CallExpression[callee.property.name='insertAdjacentHTML']", message: '不得使用 insertAdjacentHTML' },
        { selector: "NewExpression[callee.name='Function']", message: '不得使用 new Function' },
      ],
      'no-eval': 'error',
      'no-implied-eval': 'error',
      'vue/multi-word-component-names': 'off',
      'vue/max-attributes-per-line': 'off',
      'vue/singleline-html-element-content-newline': 'off',
      'vue/html-self-closing': 'off',
    },
  },
)
