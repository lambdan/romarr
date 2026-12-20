import { shallowRef } from 'vue'

// In-page replacements for window.confirm/prompt: mobile browsers may suppress native dialogs,
// which then return false at once and the button seems to do nothing.

export interface DialogRequest {
  message: string
  input: boolean
  resolve: (value: string | null) => void
}

export const current = shallowRef<DialogRequest | null>(null)

function open(message: string, input: boolean): Promise<string | null> {
  current.value?.resolve(null)
  return new Promise((resolve) => {
    current.value = {
      message,
      input,
      resolve: (value) => {
        current.value = null
        resolve(value)
      },
    }
  })
}

export async function ask(message: string): Promise<boolean> {
  return (await open(message, false)) !== null
}

export async function askText(message: string): Promise<string | null> {
  return open(message, true)
}
