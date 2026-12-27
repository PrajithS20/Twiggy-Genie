import * as Dialog from '@radix-ui/react-dialog'
import * as Collapsible from '@radix-ui/react-collapsible'
import { Check, ChevronDown, CircleAlert, X } from 'lucide-react'
import { type ReactNode } from 'react'
import { motion } from 'motion/react'
import { type Recommendation, type Cart, type Sort, type Item } from './api'

// Local shadcn-style primitives keep the focus trap, keyboard navigation and ARIA states.
export function Modal({title, children, close}: {title:string; children:ReactNode; close:()=>void}) {
  return <Dialog.Root open onOpenChange={open => {if (!open) close()}}>
    <Dialog.Portal>
      <Dialog.Overlay className="fixed inset-0 z-40 bg-black/35"/>
      <Dialog.Content aria-describedby={undefined} className="modal">
        <Dialog.Title className="text-xl font-bold">{title}</Dialog.Title>
        <Dialog.Close className="close" aria-label="Close"><X size={20}/></Dialog.Close>
        {children}
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>
}

export type ToolCall = { name:string; ok?:boolean; args:object; result?:object; ms?:number }
const descriptions:Record<string,string> = {
  view_cart:'Read your cart and limits', search_restaurants:'Checked open restaurants and matching dishes',
  add_to_cart:'Added a dish', update_cart:'Updated the cart', preview_order:'Prepared the order preview',
  place_order:'Placed the order', track_order:'Checked delivery status', cancel_order:'Cancelled the order'
}
export function Trace({tools,status}: {tools:ToolCall[];status:string}) {
  if (!tools.length) return null
  return <Collapsible.Root className="trace">
    <Collapsible.Trigger className="pill">
      {tools.some(tool => tool.ok === false) ? <CircleAlert size={17}/> : <Check size={17}/>}
      {tools.length} tool {tools.length === 1 ? 'call' : 'calls'} <ChevronDown size={17}/>
    </Collapsible.Trigger>
    <Collapsible.Content>
      <ol>{tools.map((tool,index) => <li key={index}>
        {tool.ok === undefined ? 'Checking…' : tool.ok ? descriptions[tool.name] || tool.name : 'Rejected · '+tool.name}
        <details><summary>{tool.name} {tool.ms != null && '· '+tool.ms+' ms'}</summary>
          <pre>{JSON.stringify({arguments:tool.args,result:tool.result},null,2)}</pre>
        </details>
      </li>)}</ol>
      {['preview','reconfirm'].includes(status) && <small>Waiting for your confirmation</small>}
    </Collapsible.Content>
  </Collapsible.Root>
}

const photos: [RegExp,string][] = [
  [/dosa/i,'dosa'], [/pav bhaji/i,'pav'], [/chilli paneer|manchurian/i,'chilli'],
  [/chicken biryani/i,'biryani'], [/idli|vada/i,'idli'], [/thali|paratha|chole/i,'thali'],
  [/chaat|puri|bhel/i,'chaat'], [/noodle/i,'noodles'], [/salad|sprouts/i,'salad'],
  [/paneer/i,'paneer'], [/chicken/i,'chicken'], [/rice|veg dum biryani/i,'rice'],
  [/prawn/i,'prawn'], [/gulab/i,'jamun'], [/roll/i,'roll'], [/khichdi|upma/i,'khichdi']
]
export function FoodPhoto({name}: {name:string}) {
  const photo = photos.find(([pattern]) => pattern.test(name))
  return photo ? <img alt="" src={'/food/'+photo[1]+'.jpg'}/> : <div className="food-fallback"><img alt="" src="/genie.png"/></div>
}

export function Breakdown({items}: {items:Item[]}) {
  const totals = new Map<string,number>()
  for (const item of items) for (const share of item.shares ?? []) {
    totals.set(share.name,(totals.get(share.name) ?? 0) + share.subtotal)
  }
  return <div className="breakdown">{Array.from(totals,([name,total])=><div key={name}>
    <b>{name}</b><span>₹{total}</span>
    <small>{items.flatMap(item=>item.shares?.filter(s=>s.name===name).map(s=>s.quantity+' × '+item.name) ?? []).join(', ')}</small>
  </div>)}</div>
}

export function Recommendations({items, cart, disabled, choose, sort, historical}: {
  items:Recommendation[]; cart:Cart; disabled:boolean; choose:(dish:Recommendation)=>void; sort:(value:Sort)=>void; historical:boolean
}) {
  return <><div className="cards">{items.map((dish,index) => {
    const selected = cart.items.some(item => item.dish_id === dish.dish_id)
    return <motion.article key={dish.dish_id} initial={{opacity:0,y:6}} animate={{opacity:1,y:0}}
      transition={{delay:index*.05,duration:.2}} className={selected ? 'dish selected' : 'dish'}>
      <div className="photo"><FoodPhoto name={dish.name}/>{selected && <span><Check size={16}/>{historical ? 'Selected then' : 'In cart'}</span>}</div>
      <div className="dish-content">
        {!!dish.labels?.length && <div className="match-label">{dish.labels.join(' · ')}</div>}
        <h3><i className={dish.veg_type} aria-label={dish.veg_type}/>{dish.name}</h3>
        <small>{dish.restaurant} · {dish.eta_minutes} min · ★ {dish.rating} · Spice {dish.spice_level}/5</small>
        <div className="price"><b>₹{dish.price}</b>
          <button aria-label={selected ? (historical ? 'Selected then' : 'In cart') : 'Select '+dish.name} disabled={selected || disabled} onClick={()=>choose(dish)}>{selected ? <Check/> : '+'}</button>
        </div>
        <details><summary>Why this dish?</summary><ul>{dish.checks.map(check => <li key={check}>{check}</li>)}</ul></details>
      </div>
    </motion.article>
  })}</div>
  {!disabled && <label className="sort-options">Compare by
    <select value="" onChange={e=>sort(e.target.value as Sort)}>
      <option value="" disabled>Choose a ranking</option>
      <option value="match">Best match</option><option value="cheap">Cheapest</option>
      <option value="fast">Fastest</option><option value="rating">Highest rated</option>
      <option value="mild">Less spicy</option>
    </select>
  </label>}</>
}
