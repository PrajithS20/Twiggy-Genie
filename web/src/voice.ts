import type { Reply } from './api'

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
export function spokenReply(reply:Reply) {
  const cart = reply.order?.cart ?? reply.cart
  const dishes = list.format(cart.items.slice(0,3).map(i=>i.quantity+' '+i.name.replace(/ \(([^)]+)\)/g, ', $1')))
  const more = cart.items.length > 3 ? ', plus '+(cart.items.length-3)+' more dishes' : ''
  const options = list.format(reply.recommendations.slice(0,3).map(d=>d.name))
  switch (reply.status) {
    case 'preview': {
      const notes = reply.reply.split('\n').filter(line=>/ is available for |couldn’t find/i.test(line))
      return [...notes.map(words),'I’ve got '+dishes+more+' for '+rupees(cart.total)+'. Delivery should take '+minutes(cart.eta_minutes)+'. Would you like me to place that order?'].join(' ')
    }
    case 'reconfirm': return 'That comes to '+rupees(cart.total)+', which is over two thousand. Should I go ahead? Please confirm once more.'
    case 'placed': return 'You’re all set! I placed your order. I’ll keep you posted as it gets on its way.'
    case 'declined': return 'Of course. I’ll leave it in your cart.'
    case 'empty': return 'Your cart is empty. What are you in the mood for?'
    case 'cart': return dishes ? 'You’ve got '+dishes+more+' in your cart, for '+rupees(cart.total)+'.' : 'Your cart is empty.'
    case 'options': return options ? 'I can offer '+options+'. Which sounds good? You can say first, second, or third.' : 'What else would you like to try?'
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

export function deviceSpeech(text:string, finish:()=>void) {
  if (!window.speechSynthesis) { finish(); return }
  const voices = window.speechSynthesis.getVoices().filter(v=>v.lang.toLowerCase().startsWith('en'))
  const natural = (name:string) => /natural|neural|premium|enhanced|google/i.test(name)
  const indian = (lang:string) => /^en[-_]in$/i.test(lang)
  const voice = voices.find(v=>indian(v.lang)&&natural(v.name))
    ?? voices.find(v=>natural(v.name)) ?? voices.find(v=>indian(v.lang))
  const speech = new SpeechSynthesisUtterance(text)
  if (voice) speech.voice = voice
  speech.lang = voice?.lang ?? 'en-IN'
  speech.rate = .95
  speech.onend = finish
  speech.onerror = finish
  window.speechSynthesis.speak(speech)
}
