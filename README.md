# DTechBot 🤖🎮

<p align="center">
  <a href="https://dtech1234.github.io/DTechbot/architecture-flow.html">
    <img src="docs/architecture.png" alt="Diagrama de como o DTechBot funciona: entradas (microfone, chat, OBS, Ctrl+C no PoE2), cérebro, IA e saída no chat ou em voz" width="860">
  </a>
  <br>
  <sub>▶️ <a href="https://dtech1234.github.io/DTechbot/architecture-flow.html">Clique na imagem para ver o diagrama animado</a>: escolha um cenário e acompanhe uma mensagem do começo ao fim.</sub>
</p>

Um companheiro de IA leve para um único canal da Twitch. Ele fica no chat como um viewer animado: responde quando você chama por voz ou pelo chat (escrevendo ou falando), olha a sua gameplay pelo OBS, pesquisa na internet informações do jogo e cuida de algumas tarefas de moderação. No Path of Exile 2 ele vira coach e diz o que fazer com cada item que você copia. Tudo isso sem deixar o jogo ou a live mais pesados.

O bot fala **português (pt-BR)** e foi pensado para lives de RPG. Ele é simpático e engraçado, e nunca deixa uma menção sem resposta: quando não tem nada útil para dizer, conta uma piada gamer.

## Funcionalidades

- **💬 Respostas no chat.** Responde a menções `@dtechbot` com mensagens curtas e descontraídas (até ~20 palavras). Tem cooldowns e um limite de envio bem abaixo dos limites da Twitch.
- **🎙️ Chamada por voz.** Fale "dtechbot" no microfone e ele responde em cerca de 1 s. A fala é transcrita **no seu PC**, na CPU, com o faster-whisper, e nenhum áudio sai da sua máquina.
- **🔊 Resposta falada.** Ele pode responder em voz alta em vez de escrever no chat (ou fazer as duas coisas), com vozes neurais naturais em pt-BR (edge-tts). Cada frase pede as vozes Antonio e Francisca ao mesmo tempo e toca a que chegar primeiro. Se o serviço da Microsoft demorar ou cair, uma voz local (Piper, roda na CPU, sem internet) fala no lugar, então o bot sempre fala. O OBS coloca a voz na live, e o bot para de ouvir o microfone enquanto fala, para não se chamar sozinho.
- **👀 Visão quando você pede.** Quando você pergunta algo como "que boss é esse?", ele tira um print pequeno do OBS (JPEG 640×360) e manda para a IA. Telas pretas, de carregamento ou que não mudaram são ignoradas.
- **🔎 Ajudante de jogo.** Para dados exatos (drops, builds, localizações) ele pesquisa na internet com o Tavily e responde com base nos resultados, em vez de inventar.
- **🧙 Coach de Path of Exile 2.** Quando a categoria da live é Path of Exile 2, ele responde como um jogador experiente, consultando uma base local com os dados do jogo (uniques, gemas de skill e suporte, passivas, keystones, ascendências) tirada do [poe2db.tw](https://poe2db.tw), e os preços atuais do [poe.ninja](https://poe.ninja). Sabe dizer quanto vale um item, o que vale a pena vender e quais suportes combinam com uma skill. Monte a base uma vez com `scripts\build_poe2_kb.py`.
- **💰 Checagem de itens do PoE2.** Aperte Ctrl+C sobre um item no jogo (Ctrl+Alt+C mostra também os tiers) e o bot diz na hora o que fazer: anunciar no trade e por quanto, vender no Currency Exchange, desencantar no vendedor (shards) ou reciclar no Salvage Bench. Usa o poe.ninja para moedas, gemas e uniques, e a busca oficial do trade para itens raros. Cliente do jogo em inglês. Ajustes em `LOOT_CHECK`, `LOOT_MIN_SELL_EXALTED` e `LOOT_REPLY`.
- **🛠️ Assistente da live (só o streamer, por voz ou chat):**
  - mudar o título da live ou a categoria do jogo
  - fixar ou desfixar uma mensagem ("fixa que fui almoçar")
  - limpar o chat
  - dar timeout em um viewer (só depois de você dizer "confirma")
  - ligar ou desligar os avisos de palavrão
- **🛡️ Segurança.** As mensagens do chat são tratadas como dados não confiáveis (proteção contra prompt injection). Toda resposta passa por um limite de tamanho e por um filtro que remove links e palavras bloqueadas, e o bot nunca fala palavrão.
- **💸 Econômico.** Feito para os planos gratuitos das APIs: limite de chamadas por minuto e por dia, e um medidor de uso (`logs/usage.json`).

## Como funciona

```text
 Microfone ──► VAD local + faster-whisper ──┐
                                            │  (palavra de chamada "dtechbot")
 Chat da Twitch (EventSub) ─────────────────┼──► Cérebro ──► IA (Gemini / OpenRouter)
                                            │    ▲  │          │
 Print do OBS (quando pedido) ──────────────┘    │  │   pesquisa Tavily (opcional)
 PoE2: poe2db (local) + poe.ninja ───────────────┘  │
                                                    ▼
                     Filtro de segurança ──► Limite de envio ──┬──► Chat da Twitch (Helix)
                                                               └──► Voz (edge-tts) ──► OBS

 PoE2: Ctrl+C num item ──► leitor de itens ──► veredito (poe.ninja + trade oficial) ──► chat ou voz
```

Tudo roda em um único event loop do `asyncio`. O trabalho que trava (prints, Whisper) roda em threads, e cada tarefa longa é supervisionada: uma chamada de API que falha ou uma queda de rede nunca derruba o bot no meio da live. O diagrama animado do topo está em [docs/architecture-flow.html](docs/architecture-flow.html) e publicado no [GitHub Pages](https://dtech1234.github.io/DTechbot/architecture-flow.html).

## Tecnologias

| Parte | Escolha |
|---|---|
| Linguagem | Python 3.11+ |
| Twitch | [TwitchIO](https://twitchio.dev) 3.3 (EventSub + Helix, selo de Bot de chat) |
| IA | Gemini `gemini-3.5-flash-lite` pela API compatível com OpenAI, com OpenRouter de reserva |
| Visão | OBS WebSocket v5 (`obsws-python`) + detecção de mudança com Pillow/numpy |
| Ouvir | `faster-whisper` (`base`, int8, CPU) + `sounddevice` |
| Falar | `edge-tts` (vozes neurais da Microsoft, grátis) + `piper-tts` (voz local de reserva) |
| Pesquisa na web | Tavily (1.000 créditos grátis por mês) |
| Dados do PoE2 | Cópia local do [poe2db.tw](https://poe2db.tw) (CC BY-NC-SA) + preços do [poe.ninja](https://poe.ninja) |
| Checagem de itens | Área de transferência do Windows (ctypes) + busca oficial do trade (`pathofexile.com/trade2`) |

## Como começar

### 1. Requisitos

- Windows com Python 3.11+ (desenvolvido com [uv](https://github.com/astral-sh/uv) e Python 3.12)
- Uma **conta da Twitch separada** para o bot, com 2FA e telefone verificado. Ela precisa seguir o canal se o chat estiver no modo só para seguidores.
- Uma chave da API do Gemini, do [Google AI Studio](https://aistudio.google.com)
- Opcional: OBS com o servidor WebSocket ligado (visão) e uma chave do Tavily (pesquisa)

### 2. Instalar

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
copy .env.example .env
```

### 3. Registrar um app na Twitch

Em [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps), registre um aplicativo:

- **OAuth Redirect URL:** `https://localhost:4343/oauth/callback`
- **Categoria:** Chat Bot
- **Tipo de cliente:** Confidencial

Copie o Client ID e um Client Secret novo para o `.env`. Depois, descubra os IDs numéricos das contas:

```powershell
.venv\Scripts\python.exe scripts\get_ids.py <login_do_bot> <seu_canal>
```

Preencha o resto do `.env` (todas as opções estão em [.env.example](.env.example)).

### 4. Rodar e autorizar

```powershell
.venv\Scripts\python.exe main.py
```

Na primeira vez, o bot mostra dois links locais:

1. **Link do bot.** Abra numa janela anônima, logado na **conta do bot**, e clique em Autorizar.
2. **Link do dono** (`channel:bot`). Abra no seu navegador normal, logado **no seu canal**, e clique em Autorizar.

O navegador vai avisar sobre o certificado do localhost (feito pelo próprio bot). Clique em *Avançado → Continuar para localhost*. Os tokens ficam salvos no `tokens.db`, então o bot não pede login de novo quando reinicia.

### 5. Colocar a voz do bot na live (opcional)

Coloque `BOT_REPLY_MODE=voice` (ou `both`) no `.env`. Para a voz local de reserva, baixe o modelo uma vez (~63 MB):

```powershell
mkdir models\piper
curl.exe -L -o models\piper\pt_BR-faber-medium.onnx https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx
curl.exe -L -o models\piper\pt_BR-faber-medium.onnx.json https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx.json
```

 No OBS, se o Áudio da Área de Trabalho já é capturado, não precisa fazer mais nada. Se não, adicione uma fonte **Captura de áudio de aplicativo** apontando para a janela do terminal onde o bot roda.

## Configurações principais

Todas as configurações ficam no `.env`. Algumas úteis:

| Variável | Padrão | O que faz |
|---|---|---|
| `VOICE_ENABLED` | `true` | Chamada pelo microfone |
| `VOICE_MODEL` | `base` | Use `small` para entender melhor, gastando mais CPU |
| `VISION_ENABLED` | `true` | Prints do OBS (precisa do `OBS_PASSWORD`) |
| `BOT_UNPROMPTED` | `false` | Deixa o bot comentar sozinho de tempos em tempos |
| `BOT_PROFANITY_WARN` | `false` | Avisa quem fala palavrão (também dá para ligar por voz na live) |
| `BOT_REPLY_MODE` | `chat` | `chat`, `voice` (só fala) ou `both` (os dois) |
| `TTS_VOICE` | `pt-BR-AntonioNeural,pt-BR-FranciscaNeural` | Vozes que disputam cada frase; toca a mais rápida |
| `TTS_LOCAL_AFTER_S` | `3` | Segundos até a voz local entrar na disputa (`0` = sempre a local, a mais rápida) |
| `TTS_DEVICE` | vazio | Saída de áudio da voz (parte do nome, ex.: `Astro A50 Game`) |
| `TTS_MUTE_MIC` | `true` | Ignora o microfone enquanto o bot fala; use `false` se usa fone |
| `TAVILY_API_KEY` | vazio | Liga a pesquisa na internet para perguntas sobre o jogo |
| `LLM_MAX_CALLS_PER_DAY` | `800` | Limite diário de chamadas à IA |
| `POE_NINJA_CONTACT` | vazio | Contato (e-mail ou Discord) que o poe.ninja pede para usar a API de preços |
| `LOOT_CHECK` | `true` | Checagem de itens do PoE2 com Ctrl+C |
| `LOOT_MIN_SELL_EXALTED` | `5` | Abaixo deste valor (em Exalted Orbs) o bot manda desencantar ou reciclar |
| `LOOT_REPLY` | vazio | Onde sai o veredito: `chat`, `voice` ou `both` (vazio = igual ao `BOT_REPLY_MODE`) |

A personalidade do bot (prompt, guia de estilo, piadas, listas de bloqueio e vocabulário de voz) fica em [src/persona/](src/persona/).

## Scripts úteis

| Comando | Para que serve |
|---|---|
| `scripts\voice_test.py` | Testa o microfone e a palavra de chamada (sem Twitch, sem IA) |
| `scripts\tts_test.py` | Fala uma frase com a voz do bot (`--devices` lista as saídas de áudio) |
| `scripts\vision_test.py` | Tira um print do OBS e pergunta para a IA o que tem nele (salva `logs/vision_test.jpg`) |
| `scripts\build_poe2_kb.py` | Baixa os dados do PoE2 do poe2db para `data/poe2/` (uma vez; ~30 min; `--refresh` depois de um patch grande) |
| `scripts\coach_test.py` | Faz perguntas de PoE2 ao bot como se fosse você (sem Twitch; mostra a resposta e o tempo) |
| `scripts\loot_test.py` | Checa itens sem Twitch: copie itens no jogo com Ctrl+C e veja o veredito (`--once` lê o que já está copiado) |
| `scripts\usage.py` | Chamadas e tokens de IA de hoje e do mês, mais os créditos do Tavily |
| `python -m pytest -q` | Roda os testes |

Rode cada script com `.venv\Scripts\python.exe`.

## Estrutura do projeto

```text
main.py              ponto de entrada: liga as peças e supervisiona as tarefas
src/
  twitch_bot.py      ler/enviar no chat, login, reconexão, comandos Helix
  brain.py           monta o prompt, memória, decide se e o que responder
  assistant.py       comandos do streamer (título, jogo, fixar, limpar, timeout)
  audio.py           microfone + VAD + transcrição local
  tts.py             resposta falada (disputa de vozes edge-tts + Piper local) e escolha chat/voz
  vision.py          print do OBS e detecção de mudança
  search.py          pesquisa na web com Tavily
  knowledge.py       base local do PoE2 (busca por nome e BM25)
  poe2db.py          leitura das páginas do poe2db (usado por scripts/build_poe2_kb.py)
  prices.py          preços do PoE2 no poe.ninja
  clipboard.py       vigia o Ctrl+C de itens na área de transferência
  poe2item.py        lê o texto de um item copiado no PoE2
  trade.py           busca de itens parecidos no trade oficial
  loot.py            veredito: vender (onde e por quanto), desencantar ou reciclar
  safety.py          limpeza da entrada e filtro da saída
  rate_guard.py      limite de envio de mensagens
  budget.py, usage.py  orçamento e medição das chamadas de API
  llm/               adaptadores de IA (compatível com OpenAI + reserva)
  persona/           prompt, exemplos, piadas, listas de bloqueio
tests/               testes com pytest (sem chamar APIs de verdade)
```

## Privacidade

- O áudio do microfone é transcrito no seu PC e nunca é enviado.
- Os prints e o chat vão para o provedor de IA. O plano grátis do Gemini pode usar esses dados para melhorar os produtos do Google, por isso o bot só captura o que o OBS já mostra para os viewers.
- O texto das respostas faladas vai para o serviço de voz da Microsoft (edge-tts). A voz local de reserva roda no seu PC.
- A checagem de itens lê a área de transferência só quando ela muda, e descarta sem registrar tudo o que não for um item do PoE2. Os atributos do item vão para a busca oficial do trade.
- Os dados do PoE2 ficam em `data/`, fora do git (o conteúdo do poe2db é CC BY-NC-SA, para uso pessoal).
- Os segredos ficam só no `.env`, que fica fora do git junto com o `tokens.db` e a pasta `certs/`.

## Situação

O bot já foi usado em lives de verdade. Próximos passos: testar o coach de PoE2 e a checagem de itens numa live, ajustar a personalidade, memória e resumos do chat, e controles simples durante a live. As decisões de projeto e as pesquisas ficam no [CLAUDE.md](CLAUDE.md).
