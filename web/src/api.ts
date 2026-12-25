export type Profile = {
  city: string; diet: string; budget: number; address: string; allergens: string[]
  lat?: number | null; lng?: number | null
}
export type Item = { name: string; dish_id: string; quantity: number; subtotal: number; price: number; eta_minutes: number }
export type Cart = { items: Item[]; total: number; budget: number; eta_minutes: number; restaurant_id: string | null }
export type Order = { order_id: string; status: string; cart: Cart }
export type Reply = { type: 'done'; status: string; reply: string; cart: Cart; order: Order | null; mode: string }
export type Event = Reply | { type: 'tool'; name: string } | {type: 'text'; text: string} | {type: 'error'; reply: string}

export async function api<T>(path: string, token = '', body?: unknown, method = body ? 'POST' : 'GET'): Promise<T> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  if (token) headers.Authorization = 'Bearer ' + token
  const response = await fetch('/api/' + path, { method, headers, body: body ? JSON.stringify(body) : undefined })
  if (!response.ok) {
    const data = await response.json()
    throw new Error(typeof data.detail === 'string' ? data.detail : 'Check the information you entered.')
  }
  return response.json()
}

export async function track(token: string, id: string, signal: AbortSignal, update: (order: Order) => void) {
  const response = await fetch('/api/orders/' + id + '/events', {
    signal, headers: {Authorization: 'Bearer ' + token}
  })
  if (!response.ok || !response.body) throw new Error('Tracking unavailable')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    pending += value
    const chunks = pending.split('\n\n')
    pending = chunks.pop() || ''
    for (const chunk of chunks) {
      if (chunk.startsWith('data: ')) update(JSON.parse(chunk.slice(6)))
    }
  }
}

export async function chat(token: string, text: string, onEvent: (event: Event) => void) {
  const response = await fetch('/api/chat', {
    method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token },
    body: JSON.stringify({text})
  })
  if (!response.ok || !response.body) throw new Error('Check your connection and sign in again if needed.')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  let finished = false
  while (true) {
    const { done, value } = await reader.read()
    if (done) break
    pending += value
    const chunks = pending.split('\n\n')
    pending = chunks.pop() || ''
    for (const chunk of chunks) {
      if (!chunk.startsWith('data: ')) continue
      const event: Event = JSON.parse(chunk.slice(6))
      if (event.type === 'error') throw new Error(event.reply)
      onEvent(event)
      if (event.type === 'done') finished = true
    }
  }
  if (!finished) throw new Error('The connection dropped. Check your cart before trying again.')
}
