// City dialogue engine – a standalone, reusable module (no DOM, no renderer). Picks believable conversations between NPCs from a large local library, by
// role pairing, place, time of day, city events and the REAL JARVIS status (e.g. a security guard only says "all quiet" when nothing is wrong).
// Guarantees: a conversation is never repeated until much of the library has been used, the same pair does not talk again immediately, frequency is
// configurable, and dialogue is only ever TEXT shown in bubbles – it can never run a command. AI-generated dialogue (cached by the backend) can be added with addGenerated().
export const ROLES = ["developer", "engineer", "researcher", "security", "admin", "trader", "analyst", "visitor", "maintenance", "aitech"];
export const PHASES = ["morning", "afternoon", "evening", "night"];
const SLOTS = {
  project: ["the JARVIS update", "the voice module", "the city renderer", "the agent network", "the automation engine", "the memory system", "the new dashboard", "the Operations Centre"],
  bug: ["a race condition", "a memory leak", "a flaky test", "an off-by-one error", "a null pointer", "a stale cache", "a broken migration"],
  feature: ["workflow branching", "the remote command panel", "agent delegation", "project memory", "the NPC system", "dark mode tweaks", "the new theme"],
  market: ["crypto", "the forex desk", "gold", "the tech stocks", "the commodities board", "the futures"],
  dataset: ["the telemetry data", "last night's logs", "the agent run history", "the model comparison", "the usage numbers"],
  topic: ["pattern detection", "anomaly scoring", "the new intelligence report", "language model drift", "the signal analysis"],
  place: ["the command hub", "the control room", "the plaza", "the workshop", "the archive", "the trading floor"],
  food: ["coffee", "a sandwich", "some tea", "a quick bite"],
};
const T = (id, a, b, lines, o = {}) => ({ id, a, b, lines, ...o });
const LIB = [
  // ---- developers
  T("dev1", "developer", "developer", ["Have you finished the latest JARVIS update?", "Almost, just fixing the remaining bugs.", "Need a hand with the tests?", "That would be great, thanks."], { tags: ["work"] }),
  T("dev2", "developer", "developer", ["I think I found {bug} in {project}.", "Classic. Did you write a test for it?", "Not yet, writing it now.", "Push it when it's green."], { tags: ["work"] }),
  T("dev3", "developer", "developer", ["How is {feature} coming along?", "Slower than planned, but the design is solid.", "Ship it behind a flag first.", "Good idea, I'll do that."]),
  T("dev4", "developer", "developer", ["Did the build pass this morning?", "All green, for once.", "Don't jinx it.", "Too late, I already said it."], { phase: ["morning"] }),
  T("dev5", "developer", "developer", ["Code review in ten minutes?", "I'll bring my notes on {project}.", "Be gentle with the naming.", "No promises."], { phase: ["afternoon"] }),
  T("dev6", "developer", "developer", ["Who broke {project}?", "It wasn't me, I swear.", "The commit history says otherwise.", "Okay, it was me. Fixing it now."], { alert: true }),
  T("dev7", "developer", "developer", ["I refactored half of {project} yesterday.", "And did anything break?", "Only everything. It's fine now.", "Brave."]),
  T("dev8", "developer", "developer", ["Still here? It's getting late.", "One more commit and I'm gone.", "That's what you said an hour ago.", "This time I mean it."], { phase: ["evening", "night"] }),
  T("dev9", "developer", "engineer", ["Can your team expose a metric for {project}?", "Sure, I'll add an endpoint today.", "Perfect, I'll wire it into the dashboard."]),
  T("dev10", "developer", "aitech", ["Which model are you using for the agents now?", "Still the default, it handles delegation well.", "Nice. I'll test {feature} against it."]),
  T("dev11", "developer", "researcher", ["Could you share the results of {dataset}?", "I'll send them over after lunch.", "Great, they'll help the next release."]),
  // ---- engineers
  T("eng1", "engineer", "engineer", ["The cooling loop is running a bit warm.", "I'll check the sensors on the east side.", "Let me know if it climbs."], { tags: ["work"] }),
  T("eng2", "engineer", "engineer", ["Did you recalibrate the relay array?", "Twice. It keeps drifting.", "Probably the firmware. Let's flash it again."]),
  T("eng3", "engineer", "engineer", ["Power draw is up in the network district.", "That'll be the new nodes coming online.", "Fair enough. Keep an eye on it."]),
  T("eng4", "engineer", "engineer", ["The automation line is humming nicely today.", "Best uptime we've had all month.", "Knock on metal."], { alert: false }),
  T("eng5", "engineer", "engineer", ["Something is off with the scheduler.", "I'll trace the job queue.", "Tell me what you find."], { alert: true }),
  T("eng6", "engineer", "maintenance", ["Can you look at the junction box near {place}?", "On my way after this.", "Thanks, it's been flickering."]),
  T("eng7", "engineer", "security", ["Are the access doors logging properly?", "Every entry is recorded.", "Good. I'll verify the sensors."]),
  // ---- researchers
  T("res1", "researcher", "researcher", ["The latest intelligence results are interesting.", "I've just finished analysing the data.", "Anything unexpected?", "A pattern nobody predicted."], { tags: ["work"] }),
  T("res2", "researcher", "researcher", ["Have you read the new paper on {topic}?", "Only the abstract so far.", "The methods section is the good part.", "I'll read it tonight."]),
  T("res3", "researcher", "researcher", ["My hypothesis about {dataset} didn't hold.", "That's still a result.", "True. Back to the whiteboard."]),
  T("res4", "researcher", "researcher", ["I need a second pair of eyes on {topic}.", "Send me the notebook.", "It's in the shared archive."]),
  T("res5", "researcher", "analyst", ["Your charts made the finding obvious.", "Glad they helped. The data was clean.", "We should publish this internally."]),
  T("res6", "researcher", "aitech", ["Does the agent network keep a trace of every run?", "Every run is logged with its tool calls.", "That makes my audit much easier."]),
  T("res7", "researcher", "researcher", ["New discoveries today?", "Three small ones and one big question.", "Those are the best days."], { phase: ["afternoon"] }),
  // ---- security
  T("sec1", "security", "security", ["Everything looking good around the command centre?", "All systems are secure.", "Good. I'll take the east perimeter.", "Copy that."], { alert: false, tags: ["patrol"] }),
  T("sec2", "security", "security", ["Anything unusual on the monitors?", "Quiet night so far.", "Stay sharp anyway."], { phase: ["night"], alert: false }),
  T("sec3", "security", "security", ["I'm seeing an alert on the board.", "Which building?", "Checking now. Stay close.", "On my way."], { alert: true }),
  T("sec4", "security", "security", ["Access control logged three new badges this morning.", "New hires. All verified.", "Good, I'll walk them to the hub."], { phase: ["morning"] }),
  T("sec5", "security", "security", ["Shift change in an hour.", "I'll brief the next team.", "Tell them the north gate sticks."], { phase: ["afternoon", "evening"] }),
  T("sec6", "security", "admin", ["Badge audit is due this week.", "I'll pull the access list for you.", "Thank you, that saves me time."]),
  T("sec7", "security", "visitor", ["Good morning. Do you have a visitor badge?", "Yes, right here.", "Welcome to JARVIS City. The hub is straight ahead."], { phase: ["morning", "afternoon"] }),
  T("sec8", "security", "security", ["Patrol route is clear.", "I'll log it.", "Another round in twenty minutes?", "Sure."], { tags: ["patrol"] }),
  T("sec9", "security", "maintenance", ["That light at the gate is out again.", "Noted. I'll fix it before the evening shift."]),
  // ---- traders
  T("trd1", "trader", "trader", ["Markets are moving again.", "Keep an eye on the latest figures.", "I'm watching {market} closely.", "Don't chase it."], { tags: ["market"] }),
  T("trd2", "trader", "trader", ["Did you see {market} this morning?", "Opened strong, then gave it all back.", "Typical."], { phase: ["morning"] }),
  T("trd3", "trader", "trader", ["My paper portfolio is finally green.", "Paper profits count for nothing.", "They count for confidence."]),
  T("trd4", "trader", "trader", ["Risk limits are tight today.", "Good. Volatility is high.", "Let's size down."], { alert: true }),
  T("trd5", "trader", "analyst", ["What does the model say about {market}?", "Neutral, slightly bullish.", "I'll wait for confirmation."]),
  T("trd6", "trader", "trader", ["Closing bell soon.", "Flat day. I'll take it.", "See you at the review."], { phase: ["evening"] }),
  T("trd7", "trader", "trader", ["Anyone watching the overnight session?", "The night desk has it.", "Then I'm going home."], { phase: ["evening", "night"] }),
  // ---- admins
  T("adm1", "admin", "admin", ["Are you joining the meeting?", "I've got some work to finish first.", "It's only twenty minutes.", "Fine, I'll be there."], { tags: ["work"] }),
  T("adm2", "admin", "admin", ["The quarterly report needs your sign-off.", "I'll read it after lunch.", "Please do. It's urgent."]),
  T("adm3", "admin", "admin", ["Room bookings are a mess today.", "I'll reshuffle the schedule.", "You're a lifesaver."]),
  T("adm4", "admin", "admin", ["New access requests are piling up.", "I'll clear them before noon.", "Thank you."], { phase: ["morning"] }),
  T("adm5", "admin", "developer", ["Is {project} on track for release?", "Mostly. A few bugs left.", "Keep me posted."]),
  T("adm6", "admin", "visitor", ["Welcome! Are you here for the tour?", "Yes, I'm looking forward to it.", "Follow me, we'll start at the hub."], { phase: ["morning", "afternoon"] }),
  // ---- analysts
  T("ana1", "analyst", "analyst", ["The numbers for {dataset} look odd.", "Check the filters first.", "Already did. Still odd."], { tags: ["work"] }),
  T("ana2", "analyst", "analyst", ["I built a new dashboard for the team.", "Can it break down by district?", "That's the next version."]),
  T("ana3", "analyst", "analyst", ["Variance is down this week.", "Good sign, or a quiet week?", "I'll find out."]),
  T("ana4", "analyst", "researcher", ["Do you have the raw data for {topic}?", "In the archive, folder four.", "Thanks, I'll cross-check it."]),
  T("ana5", "analyst", "trader", ["The correlation broke down this afternoon.", "I noticed. Adjusting positions."], { phase: ["afternoon"] }),
  // ---- AI technicians
  T("ai1", "aitech", "aitech", ["The agents are all idle, which is unusual.", "Maybe nothing to do. I'll queue a test task.", "Good, let's see them work."], { tags: ["work"] }),
  T("ai2", "aitech", "aitech", ["The research agent just finished a long task.", "Did it cite its sources?", "It did. Nicely."]),
  T("ai3", "aitech", "aitech", ["Token usage looks fine this week.", "Costs are within budget.", "Let's keep it that way."]),
  T("ai4", "aitech", "aitech", ["The coding agent keeps asking for approval.", "That's the safety policy working.", "Better safe than sorry."]),
  T("ai5", "aitech", "developer", ["Could you make {feature} easier for the agents to call?", "I'll expose a cleaner tool.", "That'll reduce retries."]),
  T("ai6", "aitech", "aitech", ["{agents} agent(s) busy right now.", "Quiet enough for maintenance?", "Let's wait for them to finish."], { needs: ["agentsActive"] }),
  // ---- maintenance
  T("mnt1", "maintenance", "maintenance", ["Where did I leave my tools?", "Check the cart by {place}.", "Found them, thanks."]),
  T("mnt2", "maintenance", "maintenance", ["Three lights out on the east road.", "I'll take the ladder.", "Wear the harness this time."], { tags: ["work"] }),
  T("mnt3", "maintenance", "maintenance", ["Pipes near {place} are leaking.", "I'll bring the sealant.", "Be quick, it's getting wet."]),
  T("mnt4", "maintenance", "maintenance", ["Coffee break?", "Ten minutes, then the cables.", "Deal."]),
  T("mnt5", "maintenance", "engineer", ["Thanks for the wiring diagram.", "Anytime. Call me if the panel trips again."]),
  // ---- visitors
  T("vis1", "visitor", "visitor", ["It's bigger than I expected.", "And so much glowing.", "I want to see the command hub next."]),
  T("vis2", "visitor", "visitor", ["Did you get a badge?", "Yes. They gave me a map as well.", "Which way is the trading floor?", "Follow the cyan road."]),
  T("vis3", "visitor", "visitor", ["Is that a real traffic light?", "It looks like it.", "This city really is alive."]),
  T("vis4", "visitor", "developer", ["Excuse me, how do I get to the development district?", "Straight along the purple road.", "Thank you!"]),
  T("vis5", "visitor", "admin", ["I have an appointment at the hub.", "I'll check you in.", "Thanks, I'm a little early."]),
  // ---- cross-role / general (any pair)
  T("gen1", "*", "*", ["Morning, how are you?", "Good, thanks. Busy day ahead.", "Same here. See you later."], { phase: ["morning"] }),
  T("gen2", "*", "*", ["Busy day today.", "Tell me about it.", "At least the coffee is good."]),
  T("gen3", "*", "*", ["Have you seen the new update?", "Not yet. Is it good?", "Looks promising."]),
  T("gen4", "*", "*", ["I'm heading to the command hub.", "I'll walk with you.", "Sure, it's on my way."]),
  T("gen5", "*", "*", ["Everything is running smoothly.", "Let's hope it stays that way."], { alert: false }),
  T("gen6", "*", "*", ["I need another coffee.", "You and me both.", "Meet at the plaza?", "Give me five minutes."]),
  T("gen7", "*", "*", ["The system is looking good today.", "It really is. Nice lighting too."], { alert: false }),
  T("gen8", "*", "*", ["Are you joining the meeting?", "I've got some work to finish.", "No rush, it's later."]),
  T("gen9", "*", "*", ["I've got some work to finish.", "Don't let me keep you.", "See you later."]),
  T("gen10", "*", "*", ["Did you hear the alert?", "Something needs attention, I think.", "Let's hope it's minor."], { alert: true }),
  T("gen11", "*", "*", ["Lunch soon?", "Absolutely. I'm starving.", "The plaza has free benches."], { phase: ["morning", "afternoon"] }),
  T("gen12", "*", "*", ["Long day, huh?", "Almost over. Almost.", "Get some rest tonight."], { phase: ["evening"] }),
  T("gen13", "*", "*", ["Quiet around here at night.", "I like it. Everything glows.", "It's the best time of day."], { phase: ["night"] }),
  T("gen14", "*", "*", ["Look at those lights.", "The city never looks the same twice."]),
  T("gen15", "*", "*", ["{agents} agent(s) are working right now.", "Impressive. They never take a break."], { needs: ["agentsActive"] }),
];
// ---- thoughts (individual, no partner)
const THOUGHTS = {
  developer: ["Need to finish this task...", "Why does this only fail on Fridays?", "Maybe a refactor will fix it.", "Was that semicolon really the problem?"],
  engineer: ["That reading looks off...", "Should have brought the spare cable.", "Where did I put the multimeter?"],
  researcher: ["The data must be hiding something.", "What if the sample is biased?", "One more experiment, then home."],
  security: ["All quiet. Too quiet?", "Check the north gate again.", "Was that door locked?"],
  admin: ["So many emails...", "Did I confirm that room?", "Time for a break."],
  trader: ["Is this the top?", "Should I hedge?", "The chart looks interesting..."],
  analyst: ["The outlier is the story.", "Need a cleaner dataset.", "Correlation is not causation."],
  visitor: ["Where did I leave my badge?", "This city is amazing.", "Which way was the hub?"],
  maintenance: ["Where did I leave my tools?", "That bolt needs tightening.", "Time for a break."],
  aitech: ["Hope the agents behave.", "Check the logs again.", "Maybe a smaller model would do."],
  "*": ["Need to finish this task...", "Time for a break.", "I could use some coffee.", "I wonder what's for lunch."],
};
const THOUGHT_PHASE = {
  morning: ["Good morning, city.", "Need my first coffee.", "Let's make today count."], afternoon: ["Almost time for a break.", "The afternoon is flying by.", "Is it five yet?"],
  evening: ["What a nice evening.", "Nearly time to head home.", "The city looks great tonight."], night: ["Quiet night out here.", "The lights look beautiful.", "Still a few hours to go."],
};
const EVENT_LINES = {
  "Morning shift starts": ["Morning shift is starting.", "Time to get to work.", "Here we go again."],
  "Lunch break": ["Lunch time!", "I'm heading to the plaza.", "Finally, a break."],
  "Team meeting": ["Meeting is starting.", "Grab your notes.", "Let's go."],
  "Security patrol change": ["Patrol change. Anything to report?", "All clear on my route.", "Handing over now."],
  "New employees arriving": ["Welcome to the team!", "Follow me, I'll show you around.", "Nice to meet you."],
  "Maintenance operation": ["Maintenance crew is on site.", "Watch your step here.", "Back in a moment."],
  "Development team discussion": ["Dev sync starting.", "Bring the latest build.", "Let's go over the backlog."],
  "Evening shift change": ["Shift is over. See you tomorrow.", "Night crew is arriving.", "Long day. Heading out."],
};
const LOCAL_IDS = new Set(LIB.map((c) => c.id));
export function libraryStats() { return { conversations: LIB.length, thoughts: Object.values(THOUGHTS).flat().length + Object.values(THOUGHT_PHASE).flat().length, eventLines: Object.values(EVENT_LINES).flat().length, slots: Object.keys(SLOTS).length }; }

const FORBIDDEN = /(https?:\/\/|`|\$\(|\bsudo\b|\brm\s+-|\bcurl\b|\bwget\b|\bchmod\b|<\s*script|;\s*\w+\s*\()/i;
/** AI-generated or imported dialogue is plain text only: anything that looks like a command, link or markup is dropped. */
export function sanitizeConversation(c) {
  if (!c || !Array.isArray(c.lines) || c.lines.length < 2 || c.lines.length > 6) return null;
  const lines = c.lines.map((l) => String(l).replace(/\s+/g, " ").trim()).slice(0, 6);
  if (lines.some((l) => !l || l.length > 110 || FORBIDDEN.test(l))) return null;
  return { id: `gen:${c.id || lines[0].slice(0, 24)}`, a: ROLES.includes(c.a) ? c.a : "*", b: ROLES.includes(c.b) ? c.b : "*", lines, generated: true, tags: ["generated"] };
}

export function createDialogue({ rng = Math.random, config = {} } = {}) {
  const cfg = { frequency: 1, ...config };
  const generated = []; const recent = []; const pairLast = new Map(); const npcLast = new Map(); const used = new Map();
  const fill = (s, ctx) => s.replace(/\{(\w+)\}/g, (m, k) => (SLOTS[k] ? SLOTS[k][Math.floor(rng() * SLOTS[k].length)] : k === "agents" ? String(ctx.facts?.agentsActive ?? 0) : m));
  const all = () => LIB.concat(generated);
  const compat = (c, ra, rb) => (c.a === "*" && c.b === "*") || (c.a === ra && c.b === rb) || (c.a === rb && c.b === ra);
  function score(c, ctx, ra, rb) {
    if (c.phase && !c.phase.includes(ctx.phase)) return 0;
    if (c.alert !== undefined && c.alert !== !!ctx.alert) return 0;
    if (c.needs && c.needs.some((k) => !(ctx.facts && ctx.facts[k]))) return 0;
    if (c.event && c.event !== ctx.event) return 0;
    let s = (c.a === "*" ? 1 : 4) * (c.weight || 1);                  // role-specific conversations are preferred over generic ones
    if (c.a === ra && c.b === rb || c.a === rb && c.b === ra) s *= (ra === rb ? 1.5 : 1);
    if (c.phase) s *= 1.6;
    if (c.alert !== undefined) s *= 1.8;
    if (c.generated) s *= 1.3;
    const u = used.get(c.id) || 0;
    return s / (1 + u * 0.8);                                         // the more it has been heard, the less likely
  }
  return {
    config: cfg, addGenerated(list) { let n = 0; for (const c of list || []) { const s = sanitizeConversation(c); if (s && !generated.some((g) => g.id === s.id)) { generated.push(s); n++; } } return n; },
    size: () => all().length, generatedCount: () => generated.length,
    /** Returns a conversation for the pair or null (not every encounter becomes a conversation: this also applies the frequency setting and cooldowns). */
    pick(a, b, ctx, now) {
      const key = [a.id, b.id].sort().join("|");
      if (now - (pairLast.get(key) ?? -1e9) < 90 || now - (npcLast.get(a.id) ?? -1e9) < 25 || now - (npcLast.get(b.id) ?? -1e9) < 25) return null;
      if (rng() > 0.35 * cfg.frequency * (0.5 + (a.chatty + b.chatty) / 2)) return null;
      const pool = all().filter((c) => compat(c, a.role, b.role)).map((c) => [c, score(c, ctx, a.role, b.role)]).filter((x) => x[1] > 0);
      if (!pool.length) return null;
      const win = Math.min(12, Math.floor(pool.length / 2));          // never repeat one of the last few – but the window shrinks when few conversations fit, so role-specific talk is not crowded out
      const cands = pool.filter(([c]) => !recent.slice(-win).includes(c.id));
      if (!cands.length) return null;
      let r = rng() * cands.reduce((s, x) => s + x[1], 0), pick = cands[0][0];
      for (const [c, w] of cands) { r -= w; if (r <= 0) { pick = c; break; } }
      recent.push(pick.id); if (recent.length > 40) recent.shift();
      used.set(pick.id, (used.get(pick.id) || 0) + 1); pairLast.set(key, now); npcLast.set(a.id, now); npcLast.set(b.id, now);
      const flip = pick.a === b.role && pick.a !== pick.b;             // the first line is spoken by the NPC whose role the conversation starts with
      return { id: pick.id, generated: !!pick.generated, tags: pick.tags || [], lines: pick.lines.map((t, i) => ({ speaker: (i % 2) ^ (flip ? 1 : 0), text: fill(t, ctx) })) };
    },
    thought(npc, ctx) { const pool = (THOUGHTS[npc.role] || []).concat(THOUGHTS["*"], THOUGHT_PHASE[ctx?.phase] || []); return fill(pool[Math.floor(rng() * pool.length)], ctx || {}); },
    eventLine(name) { const l = EVENT_LINES[name]; return l ? l[Math.floor(rng() * l.length)] : null; },
    forgetUsage() { used.clear(); recent.length = 0; },
    isLocal: (id) => LOCAL_IDS.has(id),
  };
}
