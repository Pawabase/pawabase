// The client of ax1s-realtime, for `socket.serve(…)`. No dependencies.
//
//   import { Realtime } from "/realtime.js"
//   const live = new Realtime("/live")
//   const room = live.subscribe("room:1", (data, message) => …)
//   room.publish({ text: "Hello" })
//   room.leave()
//
// It connects again by itself, and gets what it missed. When that is too much, `onMissed` is called:
// load what you show anew.

export class Realtime {
  #url; #socket; #topics = new Map(); #waiting = new Map(); #tries = 0; #next = 1; #closed = false; #timer

  constructor(url = "/live") {
    const base = globalThis.location?.href
    this.#url = new URL(url, base)
    this.#url.protocol = this.#url.protocol.replace("http", "ws")
    this.#connect()
  }

  /** Called with "open" or "closed" when that changes. */
  onState = () => {}

  subscribe(topic, onMessage, { onMissed, onMembers, onError, after } = {}) {
    let known = this.#topics.get(topic)
    if (!known) {
      known = { last: after, members: new Map(), listeners: new Set(), sent: false, wantsMembers: false }
      this.#topics.set(topic, known)
    }
    const listener = { onMessage, onMissed, onMembers, onError }
    known.listeners.add(listener)
    const more = !!onMembers && !known.wantsMembers
    known.wantsMembers ||= !!onMembers
    if (this.#open && (!known.sent || more)) this.#ask(topic, known)
    else if (onMembers && known.sent) onMembers([...known.members.values()])
    return {
      publish: (data, name) => this.publish(topic, data, name),
      leave: () => {
        known.listeners.delete(listener)
        if (known.listeners.size || this.#topics.get(topic) !== known) return
        this.#topics.delete(topic)
        if (this.#open) this.#send({ unsubscribe: topic })
      },
    }
  }

  /** Resolves when the server has it. Rejects when it is refused, or there is no connection. */
  publish(topic, data, name) {
    return new Promise((resolve, reject) => {
      if (!this.#open) return reject(new Error("There is no connection."))
      const ref = this.#next++
      this.#waiting.set(ref, { resolve, reject })
      this.#send({ publish: topic, data, name, ref })
    })
  }

  close() {
    this.#closed = true
    clearTimeout(this.#timer)
    this.#socket?.close()
  }

  get #open() { return this.#socket?.readyState === 1 }

  #send(says) { this.#socket.send(JSON.stringify(says)) }

  #ask(topic, known) {
    known.sent = true
    this.#send({ subscribe: topic, after: known.last, members: known.wantsMembers || undefined })
  }

  #connect() {
    const socket = (this.#socket = new WebSocket(this.#url))
    socket.onopen = () => {
      this.#tries = 0
      for (const [topic, known] of this.#topics) this.#ask(topic, known)
      this.onState("open")
    }
    socket.onmessage = (event) => this.#hear(JSON.parse(event.data))
    socket.onclose = () => {
      for (const known of this.#topics.values()) known.sent = false
      for (const { reject } of this.#waiting.values()) reject(new Error("The connection was lost."))
      this.#waiting.clear()
      this.onState("closed")
      if (this.#closed) return
      // Not all at the same moment, when a server comes back.
      const wait = Math.min(10_000, 250 * 2 ** this.#tries++) * (0.5 + Math.random() / 2)
      this.#timer = setTimeout(() => this.#connect(), wait)
    }
  }

  #hear(says) {
    const waiting = this.#waiting.get(says.ref)
    if (waiting) {
      this.#waiting.delete(says.ref)
      if (says.error) waiting.reject(Object.assign(new Error(says.message), { code: says.error }))
      else waiting.resolve()
      return
    }
    const known = this.#topics.get(says.topic)
    if (!known) return
    const tell = (name, ...values) => { for (const one of [...known.listeners]) one[name]?.(...values) }
    if (says.error) return tell("onError", says)
    if (says.missed) return tell("onMissed")
    if (says.subscribed) {
      known.last ??= says.id
      if (says.members) known.members = new Map(says.members.map((member) => [member.id, member]))
    } else if (says.joined) known.members.set(says.joined.id, says.joined)
    else if (says.left) known.members.delete(says.left.id)
    else {
      known.last = says.id
      return tell("onMessage", says.data, says)
    }
    if (known.wantsMembers) tell("onMembers", [...known.members.values()])
  }
}
