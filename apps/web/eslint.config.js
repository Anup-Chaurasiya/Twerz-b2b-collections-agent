import ts from 'typescript-eslint'

export default [{ ignores: ['src/schema.ts'] }, ...ts.configs.recommended]
