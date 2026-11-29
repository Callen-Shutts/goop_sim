# Market scan: is goop_sim unique? (2026-11-26)

## Verdict

**I found no shipped or announced game with the same core.** The pieces that make up goop_sim each exist elsewhere, but no game combines them:

1. Continuous-flow **chemical process design**: reactors, columns, splitters, recycles, and purity graded on blended streams.
2. **Roguelike runs**: chemistry rolled per run, random equipment hand, a store between contracts.
3. A **DCS/HMI control-room** look, where you tune the plant live and diagnose it by reading the readouts.

The surrounding genre is crowded, though. Since about 2025 a wave of "factory roguelites" has arrived, so "factory + roguelike" will not sound new to players. The new parts are the chemical-engineering simulation underneath and the control-room fantasy. The pitch should lead with those.

## Closest neighbours

| Game | What it shares | What it lacks vs goop_sim |
|---|---|---|
| **SpaceChem / Opus Magnum** (Zachtronics) | Chemistry-themed design puzzles, a strong fan base for "engineering as a game" | Discrete molecules on a grid, hand-made puzzles, no flow, purity, roguelike runs or economy |
| **Factorio** (oil processing) | Pipes, a refinery that makes fixed fractions, cracking, outputs backing up and stalling | Fixed recipes, and a pipe segment holds only one fluid (mixing deletes fluid). No purity, no separation design. Chemistry is a small subsystem of a much bigger game |
| **Oxygen Not Included** | Pipes carrying liquids and gases, plumbing that can fail | Colony sim, and pipes carry discrete packets rather than blends |
| **Factomancer** (demo, full release planned 2026) | Pitched as Factorio meets Slay the Spire: runs, relics, adapting each run | Generic machines and fantasy theme, no chemistry |
| **A Factory Roguelike** (planned 2026), **Lazy Witch's Factory**, **ShapeHero Factory**, **Beltfed**, **Endless Engine** | Run-based factory building, orders/contracts, pick-one-of-three buffs | Item-on-belt logistics, no fluid mixing or separation, mostly mixed with tower defense |
| **Chemical Plant Worker Simulator** (2025) | Real chemical-plant setting, instruments and valves | First-person operator job sim. You run a plant someone else designed |
| **IndustrySim Virtual Platform** | Serious game about building and running an industrial site with fluid flow and chemical reactions | Educational sandbox with no Steam reviews and little traction found. Not a roguelike |
| **Oil Refinery: The Simulation** | Distillation and pipelines | Hands-on job sim, not flowsheet design |
| **Nucleares, Nuclear Reactor Simulator, Meltdown** | Panel/HMI-driven gameplay, reading parameters to keep a plant stable | Nuclear and operation-only. No building, no runs |
| **Chemical Combat**, **Wildixir** | Roguelike with combinable "reactions" | Action combat. Chemistry is flavour |
| **Academic serious games** (ChemEngGame board game, Eye4edu virtual crude unit, CRAD reactor game) | Teach unit operations | Classroom tools, not commercial games |
| **DWSIM / Aspen HYSYS** | The real flowsheet tools goop_sim imitates | Software, not games |

## What is new about goop_sim

- **Purity as the challenge, from real separation logic.** Streams are blends. Columns split each species with leaks, overloaded units lose performance, and recycles need a purge. No commercial game found grades product purity on mixed streams. Factorio deliberately avoids mixing fluids.
- **Procedural stoichiometry.** Each run rolls a new reaction chain, so the "recipe book" changes every run. Factory roguelites randomise machines and maps, not the chemistry.
- **Build, then operate.** Most factory games are build-only. Most operator sims are run-only. goop_sim has you design the flowsheet and then tune pump rates and split ratios against rated capacity, which is the real chemical-engineering loop.
- **No fail screen; you diagnose.** Reading colours, readouts and alarms (SPILL, LOOP HAS NO EXIT) to work out what is wrong is the gameplay, as in a real control room.
- **Every level is provably beatable.** The level solver guarantees each dealt run can be won, a rare guarantee for a procedural game and a real design asset.
- **The control-room aesthetic.** It is a fresh look on Steam. Nuclear sims show there is an audience for panel-driven play.

## Value and audience

- **Core audience:** Zachtronics and "thinky" players (SpaceChem and Opus Magnum each have thousands of Very Positive reviews), Factorio players who enjoy ratio and throughput planning, and roguelike players looking for something other than cards and combat.
- **Strong niche hook:** chemical, process and control engineers and students. Nothing on the market gives them their own job as a game. This group shares and promotes niche games, and design-focused outlets already run lists like "video games chemical engineers will love".
- **Secondary value: education.** Universities publish their own unit-operations games because nothing fun exists. A polished, accurate-enough game could get course or licence interest later. This is a bonus, not the main market.
- **Market tailwinds:** automation has its own Steam festival and category, and small roguelikes (Balatro, Nubby's Number Factory) show a cheap, focused, replayable game can break out.

## Risks

- **The genre label is crowded.** "Factory roguelite" now names many games, several releasing in 2026. Avoid leading with it. Lead with "design and run a chemical plant, new chemistry every run."
- **The HMI look is intentionally drab.** Real HMI design prefers gray, abstract screens (one industry article cites a Navy study where users liked game-like graphics but performed better with plain ones). That works for play but can hurt store screenshots. Make sure colour, moving flow and alarms make the trailer exciting.
- **Learning curve.** Columns, conversion, purge and purity are unfamiliar to most players. The first 10 minutes need a very gentle tutorial contract.
- **The tech stack is unusual for Steam.** pygame-ce at a fixed 1280x720 can ship, but polish, packaging and Steam Deck support take extra work.
- **This scan has limits.** Web search under-covers tiny itch.io, jam and mobile projects, and some store release dates differed between sources. A small hobby game with a similar idea may exist without changing the overall picture.

## Recommendations

1. Position it as **"SpaceChem meets a real control room, as a roguelike"**: continuous chemistry, purity, live tuning.
2. Put the **procedural chemistry and solver-backed fairness** in the store copy. They are the defensible differences from other factory roguelites.
3. Make a short **free demo** (contract 1-3). The comparable games built their followings with demos (Factomancer's demo has Very Positive reviews).
4. Show it to **chemical-engineering communities** early (subreddits, university societies). They are the most likely evangelists.
5. Keep watching Factomancer and A Factory Roguelike as they launch, to see how players respond to the run-based factory format.

## Sources

- [Chemical Plant Worker Simulator (Steam)](https://store.steampowered.com/app/3329260/Chemical_Plant_Worker_Simulator/)
- [IndustrySim Virtual Platform (Steam)](https://store.steampowered.com/app/886890), [publisher search post](https://seriousgamessociety.org/2020/03/17/industrysim-virtual-platform-looking-for-a-publisher/)
- [SpaceChem (Wikipedia)](https://en.wikipedia.org/wiki/SpaceChem), [Opus Magnum (Wikipedia)](https://en.wikipedia.org/wiki/Opus_Magnum), [Thinky Games: similar to Opus Magnum](https://thinkygames.com/games/opus-magnum/similar/)
- [Factorio fluid system](https://wiki.factorio.com/Fluid_system), [Factorio oil processing](https://wiki.factorio.com/Oil_processing), [FFF #416 Fluids 2.0](https://cf-www.factorio.com/blog/post/fff-416)
- [Oxygen Not Included piping wiki](https://oxygennotincluded.wiki.gg/wiki/Piping)
- [Factomancer (Steam)](https://store.steampowered.com/app/3979570), [Factomancer Demo](https://store.steampowered.com/app/4678410/Factomancer_Demo/)
- [A Factory Roguelike (Steam)](https://store.steampowered.com/app/4183530/), [Lazy Witch's Factory](https://feedbagel.com/post/lazy-witchs-factory-on-steam), [ShapeHero Factory](https://automaton-media.com/en/pr/shapehero-factory-lets-you-enjoy-those-fun-early-stages-of-a-factory-builder-over-and-over-with-a-blend-of-tower-defense-and-roguelite-elements/), [Beltfed](https://rogueliker.com/beltfed-roguelike-factory-defense-announcement-trailer-steam/), [Endless Engine](https://wizardhatstudio.itch.io/endless-engine)
- [Nucleares / Nuclear Reactor Simulator (Steam)](https://store.steampowered.com/app/1428420/Nucleares), [Chernobyl Simulator (Steam)](https://store.steampowered.com/app/2702630/Chernobyl_Simulator)
- [Chemical Combat (Steam)](https://store.steampowered.com/app/3490250)
- [7 Video Games Chemical Engineers Will Love (Design News)](https://www.designnews.com/materials/7-video-games-chemical-engineers-will-love)
- [ChemEngGame (IATED)](https://library.iated.org/view/DIAZ2024DES), [Eye4edu (Unimi)](https://air.unimi.it/retrieve/handle/2434/851765/1825070/[144]%20CET%20Eye4edu%20(2021).pdf), [CRAD (Chem. Eng. Education)](https://journals.flvc.org/cee/article/view/83409/80240)
- [Is going gray good for HMIs? (Automation World)](https://www.automationworld.com/article/technologies/hmi-software/great-graphics-debate-going-gray-good-hmis)
- [Steam Automation category](https://store.steampowered.com/category/automation), [Nubby's Number Factory (Wikipedia)](https://en.wikipedia.org/wiki/Nubby%27s_Number_Factory)
