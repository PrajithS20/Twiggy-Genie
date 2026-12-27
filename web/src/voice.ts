import type { Cart, Reply } from './api'

type RecognitionResult = {isFinal:boolean; 0:{transcript:string}}
type Recognition = {
  lang:string; continuous:boolean; interimResults:boolean
  start:()=>void; stop:()=>void; abort:()=>void
  onend:()=>void; onerror:(event:{error:string})=>void
  onresult:(event:{results:ArrayLike<RecognitionResult>})=>void
}
const browser = window as Window & {
  SpeechRecognition?:new()=>Recognition
  webkitSpeechRecognition?:new()=>Recognition
}
const Recognizer = browser.SpeechRecognition || browser.webkitSpeechRecognition

export function dictate(update:(text:string)=>void, end:()=>void, fail:(message:string)=>void) {
  if (!Recognizer) {
    fail('This browser has no speech recognition. You can type in the transcript box.')
    return
  }
  const mic = new Recognizer()
  mic.lang = 'en-IN'
  mic.continuous = true
  mic.interimResults = true
  let active = true
  let stopped = false
  let running = false
  let previous = ''
  let current = ''
  let restart:ReturnType<typeof setTimeout>
  const combined = () => [previous,current].filter(Boolean).join(' ').slice(0,1000)
  function start() {
    if (!active || stopped) return
    try {
      mic.start()
      running = true
    } catch {
      active = false
      fail('The microphone could not start. Try again or type your request.')
      end()
    }
  }
  mic.onresult = event => {
    if (!active) return
    current = Array.from(event.results, result=>result[0].transcript.trim()).filter(Boolean).join(' ')
    update(combined())
  }
  mic.onerror = event => {
    if (!active || event.error === 'no-speech') return
    active = false
    fail('Voice input stopped. Check microphone permissions or edit the transcript.')
    end()
  }
  mic.onend = () => {
    running = false
    if (!active) return
    if (stopped || combined().length >= 1000) {
      active = false
      end()
      return
    }
    previous = combined()
    current = ''
    restart = setTimeout(start, 120)
  }
  start()
  return active ? {
    stop() {
      stopped = true
      clearTimeout(restart)
      if (running) mic.stop()
      else { active = false; end() }
    },
    cancel() {
      active = false
      clearTimeout(restart)
      if (running) mic.abort()
    }
  } : undefined
}

const list = new Intl.ListFormat('en-IN', {style:'long',type:'conjunction'})
const minutes = (value:number) => value === 1 ? 'about a minute' : 'about '+value+' minutes'
const rupees = (value:number) => value+' rupees'
function deliveryEstimate(cart:Cart) {
  if (cart.deliveries.length <= 1) return 'Delivery should take '+minutes(cart.eta_minutes)+'.'
  const names = cart.deliveries.map(d=>d.restaurant.replace(/\s+\d+$/, ''))
  const estimates = cart.deliveries.map((d,index)=>
    (names.filter(name=>name===names[index]).length > 1 ? d.restaurant : names[index])
    +' in '+d.eta_minutes+' minutes'
  )
  return list.format(estimates)+'. Everything in '+minutes(cart.eta_minutes)+'.'
}

export function spokenReply(reply:Reply) {
  const cart = reply.order?.cart ?? reply.cart
  const dishes = list.format(cart.items.slice(0,3).map(i=>i.quantity+' '+i.name.replace(/ \(([^)]+)\)/g, ', $1')))
  const more = cart.items.length > 3 ? ', plus '+(cart.items.length-3)+' more dishes' : ''
  const options = list.format(reply.recommendations.slice(0,3).map(d=>d.name))
  switch (reply.status) {
    case 'preview': {
      const notes = reply.reply.split('\n').filter(line=>/ is available for |couldn’t find/i.test(line))
      const items = cart.deliveries.length > 1 ? 'Your order is ' + rupees(cart.total) : dishes+more+' for '+rupees(cart.total)
      return [...notes.map(words),items+'. '+deliveryEstimate(cart)+' Shall I order?'].join(' ')
    }
    case 'reconfirm': return 'That comes to '+rupees(cart.total)+', which is over two thousand. Should I go ahead? Please confirm once more.'
    case 'placed': return 'You’re all set! I placed your order. '+deliveryEstimate(cart)
    case 'declined': return 'Of course. I’ll leave it in your cart.'
    case 'empty': return 'Your cart is empty. What are you in the mood for?'
    case 'cart': return dishes ? 'You’ve got '+dishes+more+' in your cart, for '+rupees(cart.total)+'.' : 'Your cart is empty.'
    case 'options': {
      const count = Math.min(reply.recommendations.length,3)
      if (count === 1) return 'I found '+options+'. Say first to select it.'
      if (count === 2) return 'I found '+options+'. Say first or second.'
      return options ? 'I found '+options+'. Say first, second, or third.' : 'What would you like to try?'
    }
    case 'refuse': {
      const reason = reply.reply.split(/(?<=\.)\s/)[0]
      return words(options ? reason+' I can offer '+options+'. Which sounds good?' : reply.reply)
    }
    case 'info': return words(reply.reply.split(/(?<=\.)\s/).slice(0,1).join(' '))
    case 'availability': return words(reply.reply)
    default: return words(reply.reply)
  }
}

function words(text:string) {
  return text.replace(/₹\s*([\d,]+)/g, '$1 rupees')
    .replace(/\ba (\d+) min ETA\b/g, 'a delivery estimate of $1 minutes')
    .replace(/\bETA\b/g, 'delivery estimate').replace(/\b(\d+)\s*min\b/g, '$1 minutes')
}
