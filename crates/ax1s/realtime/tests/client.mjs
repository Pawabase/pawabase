// The browser client against `examples/chat`, in Node: node tests/client.mjs 127.0.0.1:18820
import { Realtime } from "../js/realtime.js"
import assert from "node:assert/strict"

const at = process.argv[2]
const until = async (what, wait = 8000) => {
  const end = Date.now() + wait
  while (!what()) {
    assert(Date.now() < end, `never: ${what}`)
    await new Promise((done) => setTimeout(done, 10))
  }
}
const sockets = []
const Real = globalThis.WebSocket
globalThis.WebSocket = class extends Real { constructor(url) { super(url); sockets.push(this) } }

const ada = new Realtime(`http://${at}/live?name=ada`)
const bob = new Realtime(`http://${at}/live?name=bob`)
let heard = [], members = []
const states = []
ada.onState = (state) => states.push(state)
ada.subscribe("room", (data, { from }) => heard.push([data, from]), { onMembers: (all) => (members = all.map((m) => m.id)) })
const room = bob.subscribe("room", () => {}, { onMembers: () => {} })
await until(() => members.length === 2)
await room.publish("one")
await until(() => heard.length === 1)
assert.deepEqual(heard[0], ["one", "bob"])

// The connection breaks; what is said meanwhile is there afterwards, once.
sockets[0].close()
await room.publish("two")
await room.publish({ three: 3 }, "named")
await until(() => heard.length === 3)
assert.deepEqual(heard.slice(1), [["two", "bob"], [{ three: 3 }, "bob"]])
assert(states.join() === "open,closed,open" || states.join() === "closed,open", states.join())

let refused
await bob.publish("a{b}", 1).catch((error) => (refused = error.code))
assert.equal(refused, "invalid_topic")
bob.close()
await until(() => members.join() === "ada")
ada.close()
console.log("client: ok")
