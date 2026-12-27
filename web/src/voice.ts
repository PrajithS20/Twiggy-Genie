import type { Cart, Reply } from './api'

export type Language = 'en' | 'hi' | 'hinglish'
export const greetings = {
  en: 'Hi, it’s Genie! What are you in the mood for today?',
  hi: 'नमस्ते, मैं जीनी हूँ। आज आप क्या खाना चाहेंगे?',
  hinglish: 'Hi, मैं जीनी हूँ। आज क्या खाने का मन है?',
}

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

export function dictate(update:(text:string)=>void, end:()=>void, fail:(message:string)=>void, language:Language = 'en') {
  if (!Recognizer) {
    fail('This browser has no speech recognition. You can type in the transcript box.')
    return
  }
  const mic = new Recognizer()
  mic.lang = language === 'en' ? 'en-IN' : 'hi-IN'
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

export function spokenReply(reply:Reply, language:Language = 'en') {
  if (language !== 'en') return indianReply(reply, language === 'hi')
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

function indianReply(reply:Reply, hindi:boolean) {
  const cart = reply.order?.cart ?? reply.cart
  const names = cart.items.map(item=>item.quantity+' '+item.name).join(' और ')
  const total = cart.total+' रुपये'
  const restaurants = cart.deliveries.map(d=>d.restaurant.replace(/\s+\d+$/, ''))
  const delivery = cart.deliveries.length > 1
    ? cart.deliveries.map((d,i)=>{
        const name = restaurants.filter(n=>n===restaurants[i]).length > 1 ? d.restaurant : restaurants[i]
        return name+' से '+d.eta_minutes+' मिनट'
      }).join(', ')+'। '
    : ''
  const eta = delivery+(hindi ? 'सब कुछ करीब '+cart.eta_minutes+' मिनट में मिल जाएगा।'
    : 'पूरी delivery करीब '+cart.eta_minutes+' मिनट में आ जाएगी।')
  const options = reply.recommendations.map(d=>d.name).join(', ')
  const choices = ['पहला','दूसरा','तीसरा'].slice(0,reply.recommendations.length).join(' या ')
  switch (reply.status) {
    case 'preview': return names+'। कुल '+total+'। '+eta+(hindi ? ' क्या ऑर्डर कर दूँ? हाँ या नहीं कहिए।' : ' Order कर दूँ? हाँ या नहीं बोलिए।')
    case 'reconfirm': return total+(hindi ? ' का ऑर्डर दो हज़ार रुपये से ज़्यादा है। फिर से हाँ कहकर पुष्टि करें।' : ' का order दो हज़ार से ज़्यादा है। Please फिर से हाँ बोलिए।')
    case 'placed': return (hindi ? 'आपका ऑर्डर हो गया है। ' : 'आपका order confirm हो गया है। ')+eta
    case 'declined': return hindi ? 'ठीक है, सामान कार्ट में रहेगा।' : 'ठीक है, items cart में रहेंगे।'
    case 'empty': return hindi ? 'आपका कार्ट खाली है। क्या खाना चाहेंगे?' : 'आपका cart खाली है। क्या खाना पसंद करेंगे?'
    case 'cart': return names ? names+'। कुल '+total+'।' : 'आपका कार्ट खाली है।'
    case 'options': return options+'। '+choices+(hindi ? ' विकल्प चुनिए।' : ' option बोलिए।')
    case 'order': {
      const status = reply.order?.status
      if (status === 'CANCELLED') return hindi ? 'ऑर्डर रद्द हो गया है।' : 'Order cancel हो गया है।'
      if (status === 'DELIVERED') return hindi ? 'आपका ऑर्डर पहुँच गया है।' : 'Order deliver हो गया है।'
      if (status === 'OUT_FOR_DELIVERY') return 'आपका ऑर्डर रास्ते में है।'
      if (status === 'PREPARING') return 'आपका खाना बन रहा है।'
      return 'आपका ऑर्डर मिल गया है।'
    }
    case 'refuse': {
      const missing = reply.reply.match(/couldn’t find (.*?) in /i)?.[1]
      const available = reply.reply.match(/I did find (.*?)\./i)?.[1]
      if (available) return missing+' नहीं मिला। '+available+' मिल गया है। क्या इसे दिखाऊँ?'
      if (options) return (missing ? missing+' नहीं मिला। ' : '')+options+'। '+choices+' चुनिए।'
      if (/closed/i.test(reply.reply)) return 'रेस्तराँ अभी बंद है। कृपया दूसरा विकल्प चुनें।'
      if (/allergen|diet|vegetarian|jain/i.test(reply.reply)) return 'यह आपकी खाने की पाबंदियों के हिसाब से सही नहीं है। कुछ और चुनें।'
      if (/budget|cost|exceed/i.test(reply.reply) && !missing) return hindi ? 'यह आपके बजट में नहीं है। कुछ और चुनें।' : 'ये आपके budget में नहीं है। कुछ और चुनें।'
      return missing ? missing+' नहीं मिला। कुछ और चाहेंगे?' : 'यह अनुरोध पूरा नहीं हो सका। नीचे विवरण देखें।'
    }
    case 'ask':
      if (/side dish/i.test(reply.reply)) return hindi ? 'साथ में क्या लेना चाहेंगे?' : 'साथ में कौन सी side dish चाहिए?'
      if (/add this or replace/i.test(reply.reply)) return hindi ? 'इसे जोड़ना है या किसी व्यंजन की जगह लेना है?' : 'इसे add करना है या किसी dish को replace करना है?'
      if (/which item.*remove/i.test(reply.reply)) return 'कौन सा व्यंजन हटाना है?'
      if (/which item|which dish/i.test(reply.reply)) return hindi ? 'कौन सा व्यंजन बदलना है?' : 'कौन सी dish बदलनी है?'
      if (/how many/i.test(reply.reply)) return 'कितने चाहिए?'
      if (/preview|confirm/i.test(reply.reply)) return hindi ? 'पहले अपना कार्ट देख लें।' : 'पहले अपना cart review कर लें।'
      return hindi ? 'आप क्या खाना चाहेंगे?' : 'आपको कौन सी dish चाहिए?'
    case 'availability': return reply.reply.replace(/ is available for ₹(\d+)/g,' $1 रुपये में मिल रहा है').replace(/I couldn’t find (.*?) in .*?within your limits\./g,'$1 नहीं मिला।')
    case 'info': {
      const price = reply.reply.match(/(.*?) from (.*?) is cheapest at ₹(\d+)/)
      if (price) return price[2]+' का '+price[1]+' सबसे सस्ता है। '+price[3]+' रुपये।'
      const rating = reply.reply.match(/(.*?) has a ([\d.]+) rating and a (\d+) min ETA/)
      if (rating) return rating[1]+' की रेटिंग '+rating[2]+' है। करीब '+rating[3]+' मिनट लगेंगे।'
      return hindi ? 'विवरण चैट में है।' : 'Details chat में हैं।'
    }
    default: return words(reply.reply)
  }
}

function words(text:string) {
  return text.replace(/₹\s*([\d,]+)/g, '$1 rupees')
    .replace(/\ba (\d+) min ETA\b/g, 'a delivery estimate of $1 minutes')
    .replace(/\bETA\b/g, 'delivery estimate').replace(/\b(\d+)\s*min\b/g, '$1 minutes')
}
