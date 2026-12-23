# The story of the stories

This is the folk tale the tool is named after, and how each part of it maps to the code. Back to the [README](../README.md).

In the forests of the Akan people, in what is now Ghana, there was a time when the world had no stories.

Every tale that had ever been told belonged to Nyame, the Sky God. He kept them in a golden box beside his throne, and the people below lived without them: no history to remember, no wisdom passed from grandmother to child, nothing to tell around the fire at night.

Kwaku Anansi, the spider, was small, and he was not strong. But he was the cleverest creature alive. So he spun a thread all the way up to the sky and asked to buy the stories.

The Sky God laughed. Great kings had tried to buy them and failed. But he named his price: bring me Onini the python, Osebo the leopard, the Mmoboro hornets that sting like fire, and Mmoatia, the fairy no one has ever seen.

Anansi was too small to fight any of them, so he used his head:

- **The python.** Anansi told Onini that his wife thought the python was shorter than a palm branch. Insulted, Onini stretched out along the branch to prove her wrong, and Anansi bound him to it while he lay there being measured.
- **The leopard.** Anansi dug a deep pit across the leopard's path. Osebo fell in, and Anansi "rescued" him with a bent sapling that sprang him straight into a trap.
- **The hornets.** Anansi poured water over a banana leaf, over himself and over the nest, and shouted that the rain had come. He held out a dry gourd as shelter, and the whole swarm flew inside. He corked it.
- **The fairy.** Anansi carved a doll, covered it in sticky gum, and set a bowl of mashed yams in its lap. Mmoatia ate the yams, and when the doll didn't thank her, she slapped it. Her hand stuck, then the other, then her feet.

Anansi carried all four up his thread to the sky. And the Sky God, who had never seen anyone pay the price before, kept his word. *"From this day,"* he said, *"all stories belong to Anansi. Let them be called Anansesem: spider stories."*

Anansi brought them down to the people.

### The pot of wisdom

There is a second tale. Later, Anansi grew greedy and tried to gather all the world's wisdom into a single clay pot, to keep it for himself. He tied the pot to his belly and tried to climb a tall tree to hide it, but the pot kept getting in the way. His young son, Ntikuma, watching from below, called up: *"Father, why not tie it to your back?"*

Anansi realised that his collected wisdom wasn't all the wisdom there was. In frustration he threw the pot down. It shattered, and the wisdom scattered on the wind across the whole world. That is why no one person holds all of it, and why everyone holds a little.

### Across the ocean

The stories didn't stay in Ghana. They crossed the Atlantic with the Akan people who were taken in the slave trade, and survived in Jamaica, the Bahamas, Suriname, Curaçao and the American South as *Anancy*, *Aunt Nancy* and *Kompa Nanzi*. In those places the small trickster who outwits the powerful became a symbol of survival and quiet resistance, and the stories are still told.

## How the legend maps to the code

The tool is named after the spider, and each part of it maps to one of the stories.

| In the legend | In anansi |
|---|---|
| **The Sky God's box.** All the stories exist, but they are locked away where people can't use them. | Hours of talks, lectures and interviews sit inside video. You can watch it, but you can't search it, quote it, or hand it to Claude. |
| **The thread to the sky.** Anansi spins a line out and climbs to where the stories are kept. | `fetch` sends a thread out to every link you give it, four at a time, and brings back each video's transcript (English captions only). |
| **The python, measured.** Length is no defence against a patient trickster. | Long videos are broken into timestamped paragraphs at every chapter and every ~45 seconds, so a three-hour podcast becomes something you can navigate. |
| **The hornets in the gourd.** A swarm, caught in a single vessel. | Paste a whole chat log, a doc or a pile of links. anansi pulls out every YouTube ID, dedupes them, and gathers the lot into one merged document (or your clipboard). |
| **The leopard and the pit.** The strong guard is tricked instead of fought. | anansi doesn't scrape YouTube with brute force. It goes through [yt-dlp](https://github.com/yt-dlp/yt-dlp), which keeps up as YouTube changes. The copy of yt-dlp that anansi downloads updates itself daily; a yt-dlp on your `PATH` is used as it is. When YouTube pushes back with rate limits or bot checks, anansi tells you plainly and doesn't keep retrying. |
| **The sticky doll.** Whatever touches it stays caught. | Every transcript is cached for 7 days. Ask about the same video again and it's back instantly, without another trip to the sky. |
| **Anansesem: spider stories.** The stories bear his name and his form. | Every result is an *anansi document*: a header (title, channel, date, duration, views, tags, chapters, description) and then the transcript, with `[m:ss]` timestamps so Claude can cite exactly where something was said. |
| **The broken pot.** Wisdom isn't meant to be hoarded in one place. | Plain text, MIT licensed, standard-library Python. Transcripts are ordinary files on disk and text on your clipboard, so Claude or any other tool can read them. |
| **Across the ocean.** The stories survive the crossing and adapt. | Runs on macOS, Linux and Windows, and works with or without Claude. `web install` (run the browser UI at login) is macOS only, and on Windows `./anansi` needs Git Bash and a `python3` command. |

<sub>The Anansi tales are retold here from Akan oral tradition, which has many versions; details vary from teller to teller, as they should.</sub>
