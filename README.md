# DTechBot 🤖🎮

<p align="center">
  <a href="https://dtech1234.github.io/DTechbot/architecture-flow.html">
    <img src="docs/architecture.png" alt="Diagrama de como o DTechBot funciona: entradas (microfone, chat, OBS, Ctrl+C de item ou de build no PoE2), cérebro, IA e saída no chat, em voz ou no planejador de builds do jogo" width="860">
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
- **💰 Checagem de itens do PoE2 (vender ou descartar).** Aperte Ctrl+C sobre um item no jogo (Ctrl+Alt+C mostra também os tiers) e pergunte "dtechbot, olha o item do Ctrl+C". A resposta segue sempre o mesmo padrão: **"Testa no mercado por X orbs do tipo Y"** (Exalted ou Divine) quando vale vender, ou **"É sucata"** e o que fazer com ele (desencantar no vendedor ou reciclar no Salvage Bench). Usa o poe.ninja para moedas, gemas e uniques, e a busca oficial do trade para itens raros. Funciona com o jogo em inglês ou em português (os atributos em português são traduzidos pelo trade oficial brasileiro). Ajustes em `LOOT_CHECK`, `LOOT_MIN_SELL_EXALTED`, `LOOT_REPLY` e `LOOT_ANNOUNCE`.
- **🧩 Serve na sua build?** Com a sua build salva (código do PoB com itens), aperte **Shift+Ctrl+C** (ou Shift+Ctrl+Alt+C) sobre o item: o bot compara ele com o que você usa no mesmo slot: **"Vale equipar: +1 nível de minion, +40 Spirit (perde 40 vida)"**, **"Dá pra craftar"** (mágico ou raro com um afixo forte e espaço para mais) ou "Pra sua build não melhora". Em builds de minion pesa nível de minion e Spirit; em todas, vida e resistências. Só regras, sem IA.
- **🎯 O que melhorar?** Com a sua build salva, diga **"dtechbot, o que eu melhoro na minha build?"**: resistências abaixo de 75%, Spirit parado e as peças mais fracas, com a essência pra começar o craft e o preço.
- **🔨 Como craftar?** Depois do Ctrl+C ou Shift+Ctrl+C, diga **"dtechbot, como crafto"** e o bot passa a receita em passos, com os orbes, omens, essências e runas de verdade (efeitos do poe2db, preços do poe.ninja), focando no que falta na sua build (ex.: resistência a raio abaixo de 75% no PoB): "Vira raro com Greater Essence of Grounding…", "Greater Exalted Orb com Omen of Dextral Exaltation (só sufixo)…", "Artificer's Orb + Perfect Storm Rune". Use Ctrl+Alt+C para ele ver prefixos e sufixos. Só regras, sem IA.
- **🌳 Builds do PoE2.** No Path of Building 2, importe o seu personagem e clique em *Export → Copy* ("Ctrl+C de build"): o bot reconhece o código e pergunta se é **a sua build** ou **a build alvo** (o código de um guia que você quer seguir). Depois, "dtechbot, quais passivas eu pego agora?" lista as próximas passivas do guia na ordem do caminho, já escolhendo a árvore certa para o seu nível quando o guia tem várias (Lv 30, Lv 60...). Ele também escreve arquivos `.build` na pasta do Build Planner do jogo: aperte **P**, escolha "DTechBot - Alvo" no menu e as passivas recomendadas aparecem destacadas na árvore, com os próximos passos marcados. Cada build sua salva vira "DTechBot - Minha build <data>", e voltar para ela é só escolher no mesmo menu. Usa a árvore oficial publicada pela GGG; sem chamada de IA.
- **🔦 Filtro de loot da sua build.** Com a sua build salva (importada no PoB **com itens e gemas**), o bot escreve `DTechBot.filter` na pasta do jogo: o seu filtro de sempre (ex.: NeverSink do FilterBlade) com, no topo, regras para os upgrades do **seu** equipamento: mais Spirit (armadura, amuleto, cetro) e mais nível de minion (elmo, amuleto, cetro), só nos tiers que superam o que você usa. Item mágico com o afixo certo ganha estrela roxa e som; raro e branco com item level para rolar o melhor tier ganham borda roxa, para você craftar. O arquivo é refeito quando a build muda ou o seu filtro online atualiza. Desligue com `LOOT_FILTER=false`.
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

## Crédito obrigatório ao autor

O DTechBot é gratuito e de código aberto, mas a [licença](LICENSE) tem uma condição: **toda live ou vídeo que usar o bot (ou uma versão modificada dele) precisa dar crédito ao autor original**, de forma visível para o público, citando **DTechBot**, **Daniel Abreu (DTech)** e **github.com/DTech1234/DTechbot**.

O jeito mais fácil é não mexer em nada: com `BOT_CREDIT=true` (o padrão), o próprio bot posta o crédito no chat sempre que é iniciado, e de novo quando alguém digita `!creditos`. Se você desligar isso, coloque o crédito num painel do canal, na descrição da live ou num overlay. Quem publicar uma versão modificada precisa manter a licença e dizer que ela é baseada no DTechBot.

## Passo a passo para montar o seu (do zero, sem saber programar)

Este guia é para Windows 10 ou 11. Leva cerca de 1 hora na primeira vez, e quase tudo é copiar e colar. Você não precisa pagar nada: todos os serviços usados têm plano gratuito.

**Como usar os comandos deste guia:** abra o menu Iniciar, digite **PowerShell** e abra o **Windows PowerShell**. Copie cada bloco de comando daqui, cole na janela (botão direito do mouse cola) e aperte Enter. Espere terminar antes de colar o próximo.

### Passo 1. Instalar as ferramentas (Git e uv)

O **Git** baixa o projeto e o **uv** instala o Python e as bibliotecas sozinho. No PowerShell:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
```

Se o Windows perguntar se o programa pode fazer alterações, clique em **Sim**. Quando terminar, **feche o PowerShell e abra outro**, para ele enxergar os programas novos.

> Sem o `winget`? Baixe o Git em [git-scm.com](https://git-scm.com/download/win) e o uv seguindo [docs.astral.sh/uv](https://docs.astral.sh/uv/getting-started/installation/).

### Passo 2. Baixar o DTechBot

Escolha uma pasta (aqui, `Documentos`) e baixe o projeto:

```powershell
cd $HOME\Documents
git clone https://github.com/DTech1234/DTechbot.git
cd DTechbot
```

A partir de agora, **todo comando deste guia é rodado dentro da pasta `DTechbot`**. Se fechar o PowerShell, volte para ela com `cd $HOME\Documents\DTechbot`.

### Passo 3. Instalar o Python e as bibliotecas

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
copy .env.example .env
```

O primeiro comando baixa o Python 3.12 (não precisa instalar o Python à parte). O segundo instala as bibliotecas e leva alguns minutos. O terceiro cria o arquivo `.env`, onde ficam as suas configurações e senhas.

> O `.env` é só seu. **Nunca mande esse arquivo para ninguém e nunca o publique**: ele guarda as chaves das suas contas.

### Passo 4. Criar a conta do bot na Twitch

O bot precisa de uma conta **separada** da sua (nunca use a sua própria conta para o bot).

1. Saia da sua conta na Twitch (ou use uma janela anônima) e crie uma conta nova, por exemplo `meucanalbot`. Esse é o nome que vai aparecer no chat.
2. Nessa conta nova, ligue a **autenticação de dois fatores** (Configurações → Segurança e privacidade). Sem isso, a Twitch não deixa registrar o app do passo 5.
3. **Verifique um número de telefone** na conta do bot (mesma tela). Muitos canais exigem isso para alguém poder falar no chat.
4. Com a conta do bot, **siga o seu canal**. Se o seu chat for só para seguidores, sem isso o bot não consegue falar.
5. Recomendado: no seu canal, deixe o bot como moderador digitando `/mod meucanalbot` no chat. É necessário para limpar o chat e dar timeout.

### Passo 5. Registrar o app do bot na Twitch

1. Logado na **conta do bot**, abra [dev.twitch.tv/console/apps](https://dev.twitch.tv/console/apps) e clique em **Register Your Application** (Registrar seu aplicativo).
2. Preencha:
   - **Name:** qualquer nome único, por exemplo `MeuCanalBot`.
   - **OAuth Redirect URLs:** `https://localhost:4343/oauth/callback` (exatamente assim).
   - **Category:** Chat Bot.
   - **Client Type:** **Confidential**.
3. Clique em **Create**. Depois clique em **Manage** no app criado.
4. Copie o **Client ID**. Clique em **New Secret** e copie o **Client Secret**: ele só aparece uma vez, então guarde-o já no `.env` (passo 7).

### Passo 6. Pegar a chave grátis da IA (Gemini)

1. Abra [aistudio.google.com/apikey](https://aistudio.google.com/apikey) e entre com uma conta Google (precisa ter 18 anos ou mais).
2. Clique em **Create API key** e copie a chave.

O plano gratuito do Gemini não cobra nada, mas o Google pode usar o que for enviado (chat e prints do jogo) para melhorar os produtos dele.

### Passo 7. Preencher o arquivo `.env`

Abra o arquivo no Bloco de Notas:

```powershell
notepad .env
```

Preencha estas linhas (escreva o valor logo depois do `=`, sem espaços e sem aspas) e salve com **Ctrl+S**:

| Linha | O que colocar |
|---|---|
| `TWITCH_CLIENT_ID=` | O Client ID do passo 5 |
| `TWITCH_CLIENT_SECRET=` | O Client Secret do passo 5 |
| `TWITCH_BOT_LOGIN=` | O nome da conta do bot, em minúsculas (ex.: `meucanalbot`) |
| `TWITCH_CHANNEL_LOGIN=` | O nome do **seu** canal, em minúsculas |
| `LLM_API_KEY=` | A chave do Gemini do passo 6 |

Agora descubra os números de identificação das duas contas (troque pelos seus nomes):

```powershell
.venv\Scripts\python.exe scripts\get_ids.py meucanalbot seucanal
```

Ele mostra dois números. Coloque o do bot em `TWITCH_BOT_ID=` e o do seu canal em `TWITCH_OWNER_ID=`, e salve o `.env` de novo.

### Passo 8. Ligar o bot e autorizar as duas contas

```powershell
.venv\Scripts\python.exe main.py
```

Na primeira vez, o bot escreve na janela **dois links** que começam com `https://localhost:4343/oauth`:

1. **Link do bot:** abra numa **janela anônima** do navegador (Ctrl+Shift+N no Chrome/Edge), entre com a **conta do bot** e clique em **Autorizar**.
2. **Link do dono** (termina com `channel%3Abot`): abra no seu **navegador normal**, logado no **seu canal**, e clique em **Autorizar**.

O navegador vai dizer que a conexão "não é particular". Isso é esperado (o certificado é feito pelo próprio bot no seu PC): clique em **Avançado** e depois em **Continuar para localhost**. Use sempre `localhost` no endereço, nunca `127.0.0.1`.

Pronto: o bot entra no seu chat e posta a mensagem de crédito. Os logins ficam salvos no arquivo `tokens.db`, então nas próximas vezes ele liga direto. Para desligar o bot, aperte **Ctrl+C** na janela do PowerShell.

### Passo 9. Testar

No chat da sua live, escreva `@meucanalbot oi, tudo bem?` (com o nome do seu bot). Ele responde em cerca de 1 a 3 segundos. Também dá para começar a mensagem com o nome dele: `meucanalbot, que jogo é esse?`

Para ligar o bot nas próximas lives, abra o PowerShell e rode:

```powershell
cd $HOME\Documents\DTechbot
.venv\Scripts\python.exe main.py
```

### Passo 10 (opcional). Chamar o bot pela voz

A voz já vem ligada (`VOICE_ENABLED=true`) e usa o microfone padrão do Windows. Fale o nome do bot (por exemplo "meucanalbot, qual o melhor build?") e ele responde. A primeira vez baixa o modelo de voz (~150 MB).

- Para testar sem a Twitch: `.venv\Scripts\python.exe scripts\voice_test.py` mostra tudo o que ele ouve e marca quando você chamou o bot.
- Para escolher outro microfone, veja os nomes com `.venv\Scripts\python.exe -c "import sounddevice as sd; print(sd.query_devices())"` e coloque parte do nome em `VOICE_DEVICE=` (ex.: `VOICE_DEVICE=USB PnP`).
- Se o nome do bot for difícil de entender, adicione apelidos em `VOICE_WAKE_WORDS=` separados por vírgula (ex.: `robozinho`).

### Passo 11 (opcional). Deixar o bot ver a tela pelo OBS

1. No OBS, vá em **Ferramentas → Configurações do servidor WebSocket**.
2. Marque **Ativar servidor WebSocket** (porta 4455).
3. Clique em **Mostrar informações de conexão** e copie a **senha do servidor**.
4. Coloque a senha em `OBS_PASSWORD=` no `.env`.

Depois disso, quando você pergunta algo como "que boss é esse?", ele olha a tela da live. Teste com `.venv\Scripts\python.exe scripts\vision_test.py`, que salva o que o bot viu em `logs\vision_test.jpg`.

### Passo 12 (opcional). Pesquisa na internet (Tavily)

Crie uma conta grátis em [tavily.com](https://tavily.com) (1.000 pesquisas por mês, sem cartão), copie a chave e coloque em `TAVILY_API_KEY=`. Assim o bot pesquisa drops, builds e localizações em vez de dizer que não sabe.

### Passo 13 (opcional). O bot responder falando

Coloque `BOT_REPLY_MODE=voice` (só fala) ou `both` (fala e escreve) no `.env`. Para a voz local de reserva, que funciona mesmo quando o serviço da Microsoft falha, baixe o modelo uma vez (~63 MB):

```powershell
mkdir models\piper
curl.exe -L -o models\piper\pt_BR-faber-medium.onnx https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx
curl.exe -L -o models\piper\pt_BR-faber-medium.onnx.json https://huggingface.co/rhasspy/piper-voices/resolve/main/pt/pt_BR/faber/medium/pt_BR-faber-medium.onnx.json
```

Teste com `.venv\Scripts\python.exe scripts\tts_test.py "olá, chat!"`. Para escolher onde a voz sai (fone, caixa), liste as saídas com `scripts\tts_test.py --devices` e coloque parte do nome em `TTS_DEVICE=`.

No OBS, se o **Áudio da Área de Trabalho** já é capturado, a voz já vai para a live. Se não, adicione uma fonte **Captura de áudio de aplicativo** apontando para a janela do PowerShell onde o bot roda. Se você não usa fone, deixe `TTS_MUTE_MIC=true` para o bot não ouvir a própria voz.

### Passo 14 (opcional). Coach e checagem de itens do Path of Exile 2

1. Baixe os dados do jogo uma vez (~35 min): `.venv\Scripts\python.exe scripts\build_poe2_kb.py`.
2. Coloque um contato seu (e-mail ou Discord) em `POE_NINJA_CONTACT=`: o poe.ninja pede isso para usar a API de preços.
3. Com a categoria da live em Path of Exile 2, o bot vira coach. Aperte **Ctrl+C** sobre um item no jogo (em inglês ou português) e diga "dtechbot, olha o item do Ctrl+C" (troque pelo nome do seu bot). Ele responde "Testa no mercado por X orbs do tipo Y" ou "É sucata". Com `LOOT_ANNOUNCE=true` ele fala sozinho logo depois do Ctrl+C. **Shift+Ctrl+C** responde outra coisa: se o item serve na sua build (passo 15). Se o Shift não copiar nada no seu jogo, dê Ctrl+C antes: o bot usa o último item copiado. Teste sem a Twitch com `.venv\Scripts\python.exe scripts\loot_test.py`.

### Passo 15 (opcional). Seguir uma build no PoE2

1. Instale o [Path of Building 2](https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2/releases) e importe o seu personagem (aba *Import/Export Build*, pelo nome da conta).
2. Clique em **Export → Copy**. O bot escreve no chat que recebeu a build. Diga "dtechbot, essa é a minha build".
3. Abra o guia que você quer seguir no PoB (*Import* do código do guia), clique em **Export → Copy** e diga "dtechbot, essa é a build alvo".
4. Pergunte "dtechbot, quais passivas eu pego agora?". No jogo, aperte **P** e escolha **DTechBot - Alvo** no menu do Build Planner para ver o caminho destacado.
5. Para voltar a uma build antiga, escolha **DTechBot - Minha build <data>** no mesmo menu. "dtechbot, volta pra build anterior" lista as que estão salvas.

Repita o passo 2 sempre que subir de nível ou mudar a árvore, para o bot saber onde você está.

**Filtro de loot da sua build:** importe o personagem no PoB com itens e gemas (passo 1). No passo 2 o bot também grava `DTechBot.filter` na pasta do jogo. No jogo, vá em **Opções → Jogo → Filtro de itens** e escolha **DTechBot** (só na primeira vez; se já estiver nele, recarregue). "dtechbot, atualiza o filtro" refaz o arquivo na hora. O seu filtro original continua intacto: para voltar, é só escolher ele de novo.

**Equipamento no trade:** "dtechbot, procura equipamento" monta uma busca no trade oficial por slot (cetro, amuleto, elmo, armadura, luvas, botas, anel, cinto), só com itens que você já pode usar no seu nível, do mais barato pro mais caro, e abre uma página com os links no seu navegador. Numa build de minion, ele procura nível de minion e Spirit (minions mais fortes e mais minions) e, em todos os slots de defesa, vida e resistências (para não morrer em segundos). Os links não vão pro chat.

### Personalizar o seu bot

- **Nome:** o bot se chama pelo nome da conta (`TWITCH_BOT_LOGIN`) no chat, na voz e na personalidade.
- **Personalidade:** o jeito de falar, os exemplos e as piadas ficam em [src/persona/](src/persona/). Dá para editar no Bloco de Notas (ex.: `notepad src\persona\system_prompt.md`) e reiniciar o bot.
- **Palavras proibidas:** `src\persona\blocklist.txt` (o bot nunca fala) e `src\persona\profanity.txt` (avisos de palavrão no chat).
- **Nomes de jogos que a voz erra:** adicione em `src\persona\voice_words.txt`. As palavras do topo valem sempre; as que ficam abaixo de um `[Nome do Jogo]` só entram quando a categoria da live é esse jogo (assim os nomes de um jogo não aparecem por engano na transcrição de outro).
- Mantenha o crédito ao autor (veja a seção [Crédito obrigatório](#crédito-obrigatório-ao-autor)).

### Atualizar para a versão mais nova

```powershell
cd $HOME\Documents\DTechbot
git pull
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
```

O seu `.env`, os logins e os dados baixados não são apagados. Depois de atualizar, compare o seu `.env` com o `.env.example` para ver se surgiram opções novas.

### Problemas comuns

| O que aconteceu | Como resolver |
|---|---|
| `winget`, `git` ou `uv` "não é reconhecido" | Feche e abra o PowerShell de novo depois de instalar. Se continuar, instale pelos links do passo 1 |
| `Missing required setting ...` ao ligar | Falta preencher essa linha no `.env` (passo 7). Confira se salvou o arquivo |
| O bot não mostra os links de login | Ele já tem os logins salvos. Para refazer, desligue o bot, apague o arquivo `tokens.db` e ligue de novo |
| Erro `verified_phone_number` no log | Verifique um telefone na conta do bot (passo 4) |
| O bot lê o chat mas não responde | Confira se a conta do bot segue o seu canal e se você usou `@nomedobot`. Veja os detalhes em `logs\dtechbot.log` |
| "A conexão não é particular" no navegador | Normal: clique em Avançado → Continuar para localhost (passo 8) |
| `redirect_mismatch` ao autorizar | A URL no app da Twitch precisa ser exatamente `https://localhost:4343/oauth/callback`, e no navegador use `localhost`, não `127.0.0.1` |
| Mudei o `.env` e nada mudou | Desligue o bot (Ctrl+C) e ligue de novo: o `.env` só é lido quando o bot inicia |
| Não ouço a voz do bot | Confira `BOT_REPLY_MODE=voice` ou `both` e o `TTS_DEVICE`, e teste com `scripts\tts_test.py` |
| `OBS screenshot failed` no log | O OBS precisa estar aberto, com o WebSocket ligado e a senha certa em `OBS_PASSWORD` (passo 11) |

O registro de tudo o que o bot faz fica em `logs\dtechbot.log`. Ele nunca grava senhas nem chaves.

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
| `BOT_CREDIT` | `true` | Posta o crédito ao autor no chat ao iniciar e no `!creditos` (exigido pela [licença](LICENSE)) |
| `TAVILY_API_KEY` | vazio | Liga a pesquisa na internet para perguntas sobre o jogo |
| `LLM_MAX_CALLS_PER_DAY` | `800` | Limite diário de chamadas à IA |
| `POE_NINJA_CONTACT` | vazio | Contato (e-mail ou Discord) que o poe.ninja pede para usar a API de preços |
| `LOOT_CHECK` | `true` | Checagem de itens do PoE2 com Ctrl+C |
| `LOOT_MIN_SELL_EXALTED` | `5` | Abaixo deste valor (em Exalted Orbs) o bot manda desencantar ou reciclar |
| `LOOT_ANNOUNCE` | `false` | `false` = só dá o veredito quando você pergunta ("olha o item do Ctrl+C"); `true` = responde logo depois do Ctrl+C, com o nome do item (ex.: `📦 Olho do Horror → Testa no mercado por 1 orb do tipo Divine.`). Com `LOOT_REPLY=chat` sai só escrito no chat. Shift+Ctrl+C (build) responde sempre |
| `LOOT_FILTER` | `true` | Com a sua build salva (código do PoB com itens), grava `DTechBot.filter` na pasta do PoE2 = o seu filtro + upgrades de Spirit e nível de minion do seu equipamento. `false` = nunca grava |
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
  poe2pt.py          traduz a cópia do jogo em português para o inglês
  pob.py             lê o código de build do Path of Building 2
  passive_tree.py    árvore oficial de passivas (caminho até as passivas do guia)
  builds.py          sua build, a build alvo, comandos e arquivos .build do jogo
  lootfilter.py      DTechBot.filter: upgrades do seu equipamento em cima do seu filtro
  gearsearch.py      buscas no trade por slot, para a sua build e o seu nível
  upgrade.py         o item do Ctrl+C é melhor que o seu? (regras)
  craft.py           receita de craft do item do Ctrl+C para a sua build
  trade.py           busca de itens parecidos no trade oficial
  loot.py            veredito: vender (onde e por quanto), desencantar ou reciclar
  safety.py          limpeza da entrada e filtro da saída
  credits.py         crédito ao autor no chat (exigido pela licença)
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
- A checagem de itens lê a área de transferência só quando ela muda, e descarta sem registrar tudo o que não for um item do PoE2. Os atributos do item vão para a busca oficial do trade. Com o jogo em português, o bot baixa uma vez por semana a lista de atributos do trade brasileiro e a de nomes do Exiled Exchange 2 (GitHub).
- As builds que você copia ficam em `data/builds/` e os arquivos `DTechBot - *.build` na pasta do Build Planner do jogo; o bot nunca mexe em outros arquivos de lá.
- Os dados do PoE2 ficam em `data/`, fora do git (o conteúdo do poe2db é CC BY-NC-SA, para uso pessoal).
- Os segredos ficam só no `.env`, que fica fora do git junto com o `tokens.db` e a pasta `certs/`.

## Situação

O bot já foi usado em lives de verdade. Próximos passos: testar o coach de PoE2 e a checagem de itens numa live, ajustar a personalidade, memória e resumos do chat, e controles simples durante a live. As decisões de projeto e as pesquisas ficam no [CLAUDE.md](CLAUDE.md).

## Licença

DTechBot © 2026 Daniel Abreu (DTech). Licença MIT com uma condição de crédito: pode usar, modificar e distribuir de graça, desde que cite o autor original em toda live ou vídeo que usar o bot. Veja o texto completo em [LICENSE](LICENSE).
