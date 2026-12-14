# ComfyUI One-Click Deploy + Chat

O template **ComfyUI One-Click Deploy** com um chat que desenha. O ComfyUI continua
igual, na porta 8188. O chat fica na porta 8080: você descreve a cena em linguagem
comum; o LLM escreve o prompt, gera a imagem no ComfyUI, confere a prévia e corrige o
que saiu diferente.

```
navegador ── :8188 ──  ComfyUI
navegador ── :8080 ──  chat (Open WebUI, com login) ──> LLM ──> ComfyUI
                                                         ├──> tags e personagens do Danbooru
                                                         └──> busca no Civitai (só leitura)
```

Imagem: `tcpassos/comfyui-cloud-chat:0.11.0`, construída sobre `tcpassos/comfyui-cloud`.

## Como usar

1. Escolha a senha do chat em `WEBUI_ADMIN_PASSWORD`.
2. **Deploy** com uma GPU de 48 GB (veja abaixo).
3. Espere ~5–6 minutos no primeiro boot (download do LLM e do modelo de imagem).
4. Abra `https://<id do pod>-8080.proxy.runpod.net` e entre com `admin@arthouse.local` e a
   senha que você escolheu. Se o assistente ainda estiver carregando, a página mostra o
   que falta e abre o chat sozinha quando ele estiver pronto.
5. Peça uma imagem, ou clique numa das sugestões da tela inicial. Cada pedido leva de
   1 a 5 minutos.

## O que dá para pedir

- Uma imagem, descrita em texto comum ou por tags.
- Um personagem de anime ou jogo pelo nome.
- Um LoRA ou outro modelo: "procure LoRAs de aquarela no Civitai e me mostre exemplos".
  O chat mostra uma galeria e instala só o que você escolher.
- Algo parecido com uma imagem do Civitai, colando o link dela.
- Instalar um LoRA por link (`.safetensors` do Hugging Face ou do Civitai).
- Mudar uma imagem pronta: refazer só uma área (o chat mostra a imagem com um pincel
  para você pintar onde mudar), refazer os detalhes mantendo a composição, ou
  aumentar a resolução.
- Uma imagem nova que segue uma anterior: a pose, a profundidade da cena ou, no Anima,
  os traços ("mesma pose, outro personagem").
- Desenhar um esboço no próprio chat para a imagem seguir (Anima).

## GPUs

| | GPUs |
|---|---|
| **Recomendadas (48 GB)** | A40, RTX A6000, L40, L40S, RTX 6000 Ada, RTX PRO 5000 |
| Funcionam, mas caras para isso | A100 80 GB, H100, RTX PRO 6000 |
| No limite, não testada | RTX 5090 (32 GB) |
| Não servem com o LLM padrão | placas de 24 GB ou menos |
| Não suportadas | V100, RTX 20xx, T4 |

Precisa de CUDA 13.0 ou mais nova no host. Uso medido numa A40: ~20 GB de VRAM para o
LLM com 64k de contexto, até ~5 GB para o ComfyUI, ~29 tokens/s.

## Portas

| Porta | Serviço |
|---|---|
| `8080/http` | Chat (Open WebUI, com login) e imagens geradas |
| `8188/http` | ComfyUI, como no template sem chat |

O ComfyUI pede um token, aqui e no template sem chat. Na primeira visita, abra o
endereço com `?token=<token>`; depois o navegador lembra. Sem `COMFYUI_TOKEN`, o pod gera
o token e mostra o link pronto nos Logs: `ComfyUI: open https://…/?token=…`. Scripts mandam o cabeçalho `Authorization: Bearer <token>`. O chat não precisa da
porta 8188: para deixar o ComfyUI fechado de vez, tire `8188/http` das portas do pod.

## Variáveis de ambiente

As do template sem chat valem igual: `CONFIG_URL`, `HF_TOKEN`, `CIVITAI_TOKEN`,
`PUBLIC_KEY`. O chat acrescenta as de baixo, que o template já preenche.

| Variável | No template | Para quê |
|---|---|---|
| `WEBUI_ADMIN_PASSWORD` | vazia | Senha do chat. Use um secret: `{{ RUNPOD_SECRET_<nome> }}`; você escolhe a senha uma vez e o gerenciador de senhas do navegador preenche. Vazia, uma senha é gerada e salva em `/workspace/open-webui/admin-credentials.txt`. Só vale no primeiro boot de um volume novo |
| `WEBUI_ADMIN_EMAIL` | `admin@arthouse.local` | Nome de login do chat |
| `LLM_URL` | Huihui-Qwen3.8-27B-abliterated UD-Q4_K_XL | Link direto do `.gguf` no Hugging Face. **Obrigatória**: sem ela o pod não sobe |
| `LLM_SHA256` | hash desse modelo | Confere o arquivo. **Ao trocar `LLM_URL`, troque ou ponha `none`** |
| `MMPROJ_URL`, `MMPROJ_SHA256` | projetor do mesmo repositório | Visão: sem ele o LLM não vê as prévias |
| `LLM_CTX` | `65536` | Tamanho do contexto |
| `LLM_EXTRA_ARGS` | `--no-reasoning-preserve --reasoning-effort medium --reasoning-budget 8192 -ctk q8_0 -ctv q8_0` | Flags extras do llama-server. O raciocínio vai até 8k tokens por resposta, para a resposta caber no contexto que sobra |
| `COMFYUI_TOKEN` | vazia | Token da porta 8188. Use um secret (pelo menos 20 caracteres de `A-Z a-z 0-9 _ -`). Vazia, o pod gera um e guarda em `/workspace/.comfyui-token` |
| `COMFYUI_AUTH_MODE` | `token` | `off` tira o token: quem tiver o endereço usa o ComfyUI e roda código no pod |
| `CONFIG_URL` | config do Anima | Tudo o que o ComfyUI instala: modelos, LoRAs e nós (veja abaixo). **Obrigatória** num volume novo |
| `HF_TOKEN`, `CIVITAI_TOKEN` | — | Para downloads restritos e para as buscas do chat (veja "Busca no Civitai"). Use secrets |
| `CIVITAI_ACCOUNT_LEVEL` | `false` | `true`: as buscas no Civitai seguem o nível de navegação da conta do `CIVITAI_TOKEN` |

A imagem não traz nenhum modelo escolhido: o LLM vem das variáveis acima e o modelo de
imagem vem do config.

### Trocar o LLM

O modelo precisa ser GGUF, suportar chamada de ferramentas no template de chat e caber
em ~42 GB junto com o contexto. Troque `LLM_URL` e `MMPROJ_URL`, e ponha `none` em
`LLM_SHA256` (ou o hash do modelo novo). Sem projetor de visão, ponha `none` em
`MMPROJ_URL`. O valor `none` existe porque o Runpod ignora um override vazio. Confira também
`LLM_EXTRA_ARGS`: `--reasoning-effort medium` só vale para modelos cujo template aceita
esse nível; para os outros, tire o flag. Cada
modelo novo precisa ser testado: o comportamento, inclusive as recusas, muda de um para
outro.

### Busca no Civitai

Vem ligada, sem nada para configurar. O LLM só consegue ler: buscar modelos e imagens e
abrir os dados de uma imagem. Ele não posta, não comenta e não baixa nada sozinho; o
download é feito depois que você escolhe e confirma.

- **Com `CIVITAI_TOKEN` no pod**, as buscas são feitas com a chave da sua conta. O
  servidor de busca roda dentro do pod só com as 7 ferramentas de leitura do Civitai;
  as que postam, comentam ou mandam mensagem não existem nele.
- **Sem a chave**, as buscas são anônimas.
- **O resultado é o que qualquer visitante vê**, com ou sem chave. Para seguir o nível
  de navegação salvo na sua conta (inclusive conteúdo adulto, se a conta permitir),
  defina `CIVITAI_ACCOUNT_LEVEL=true` junto com a chave.
- **Para desligar:** no chat, Admin Panel > Settings > External Tools. A escolha fica
  guardada no volume. Ali também há a busca no Hugging Face, que vem desligada.

Servidores de ferramentas e skills que você mesmo adicionar pelo Open WebUI são
mantidos entre os boots.

### Conversas longas

Quando a conversa ocupa 65% do contexto do LLM (`LLM_CTX`), as mensagens mais antigas
são trocadas por um resumo feito pelo próprio LLM, e as recentes ficam inteiras. O resto
do contexto fica livre para a resposta. O chat também mostra quanto desse limite a
conversa já usa. Para mudar o limite ou desligar, use as configurações de admin do chat;
a escolha é mantida.

Se uma resposta parar no meio de uma palavra, sem erro, o fim do arquivo
`/workspace/logs/llama.log` diz o porquê: `stop processing: ... truncated = 1` quer dizer
que o contexto encheu (baixe o limite da compactação), e `[stack] llama exited` quer dizer
que o llama-server caiu e foi reiniciado.

### Modelos e LoRAs fixos com o comfyforge

```bash
npx --yes comfyforge@latest init --no-interactive \
    --from https://raw.githubusercontent.com/tcpassos/arthouse/main/models/anima/comfyforge.json \
    -o minha-config.json --model "loras=<link do LoRA>"
npx --yes comfyforge@latest publish minha-config.json --json
```

Ponha o `url` retornado em `CONFIG_URL`, no lugar do valor do template. O pod instala
só o que está no config: parta sempre da configuração do Anima, senão ele sobe sem o
modelo de imagem. O link publicado **expira**: publique de novo antes do
vencimento. Os LoRAs precisam ser feitos para o Anima.

Para um LoRA avulso não é preciso nada disso: peça no chat.

### Outro modelo de imagem, ou mais de um

O template instala o Anima. O chat também trabalha com o **Krea 2** (fotos, ilustrações
e designs a partir de uma descrição, com texto na imagem), e com os dois no mesmo pod.

1. Abra [comfyforge.app](https://comfyforge.app) e ligue **Chat assistant**.
2. Marque os modelos que quer. O Krea 2 vem em dois arquivos: escolha
   `krea2_turbo_nvfp4.safetensors` (12 GB de VRAM) ou
   `krea2_turbo_fp8_scaled.safetensors` (16 GB).
3. Clique em **Publish config & get link** e ponha o link em `CONFIG_URL`, no lugar do
   valor do template.

Não há variável para dizer qual modelo usar: com mais de um instalado, o chat escolhe
pelo pedido (anime vai para o Anima, foto para o Krea 2) e usa o que você nomear. O
link publicado **expira** em 30 dias.

### Vídeo

O chat também faz **vídeo a partir de uma imagem** (Wan 2.2, em clipes de até 5
segundos que podem ser continuados) e edita vídeo: cortar, juntar, deixar mais fluido e
aumentar. Esses modelos não vêm no template. Há dois jeitos de ter:

- **Pelo comfyforge**, marcando também `wan22` e `video` nos passos acima.
- **Pedindo no chat.** Ele diz o que vai baixar e o tamanho, confere o espaço no volume
  e só instala depois que você confirma. O download segue em segundo plano.

O Wan 2.2 ocupa cerca de 40 GB. O volume de 60 GB do template **não comporta** o Anima,
o modelo do chat e o Wan 2.2 juntos: para vídeo, crie o pod com volume de 110 GB.

Há também o **LTX 2.5**, experimental: vídeo com som a partir de uma imagem, mais 40 GB.
O repositório dele no Hugging Face é fechado: o `HF_TOKEN` precisa ser de uma conta que
aceitou os termos da Lightricks.

### Custom nodes

O chat instala um custom node do ComfyUI quando você pede pelo link do repositório, e
reinicia o ComfyUI quando ele estiver parado. Um custom node é código que roda no seu
pod: peça só os que você conhece.

### Avançado: as peças por baixo do chat

O chat usa dois programas pequenos, instalados do GitHub a cada boot: o **arthouse**, que
transforma o pedido numa geração do ComfyUI, e o **mcp-danbooru**, que consulta tags e
personagens. Você só mexe nisso para fixar uma versão. O modelo de imagem não é
configurado aqui: o chat desenha com o modelo cujos arquivos o config instalou. Com
arquivos de mais de um modelo, o chat escolhe pelo pedido, e você pode dizer qual quer.

| Variável | No template | Para quê |
|---|---|---|
| `ARTHOUSE_REF`, `DANBOORU_REF` | uma tag ou commit | Versão do arthouse e do mcp-danbooru |

O `CONFIG_URL` do template é
`https://raw.githubusercontent.com/tcpassos/arthouse/<ARTHOUSE_REF>/models/anima/comfyforge.json`,
na mesma versão de `ARTHOUSE_REF`.

## Arquivos no volume (`/workspace`)

```
models/        LLM, projetor e modelos do ComfyUI (loras/, diffusion_models/, ...)
apps/          arthouse e mcp-danbooru instalados (um por commit)
arthouse/         gerações e imagens
open-webui/    chats, usuários e configurações
logs/          fetch, llama, arthouse, danbooru, open-webui, provision
comfyforge-boot.log   instalação dos modelos do ComfyUI
```

## Parar ou encerrar

- **Parar:** a GPU deixa de ser cobrada; o volume continua cobrado (tarifa de volume
  parado). Para voltar, a GPU daquela máquina precisa estar livre.
- **Encerrar:** tudo deixa de ser cobrado e o volume é apagado. Um pod novo a partir do
  template volta em ~6 minutos, sem os chats antigos.

## Problemas comuns

| Sintoma | Onde olhar |
|---|---|
| A porta 8080 não abre | `/workspace/logs/provision.log` e `open-webui.log`. A porta só abre depois que o chat foi configurado |
| O chat responde mas não gera imagem | `/workspace/logs/arthouse.log` e `comfyforge-boot.log` (modelo de imagem faltando?) |
| O LLM não sobe | `/workspace/logs/fetch.log` (download ou hash) e `llama.log` (VRAM) |
| O pod reinicia logo no início | Logs do pod: falta `LLM_URL`, falta `CONFIG_URL` num volume novo, ou a instalação do arthouse falhou (`/workspace/logs/install.log`) |
| O ComfyUI (porta 8188) responde 401 | Abra uma vez o endereço com `?token=` (o link pronto está nos Logs quando o pod gerou o token) |
| O pod para no boot com "COMFYUI_TOKEN must be at least 20 characters" ou "Runpod did not find that secret" | `COMFYUI_TOKEN` curto demais, com outros caracteres, ou apontando para um secret que não existe |
| Senha não funciona após trocar o secret | As variáveis de login só valem no primeiro boot; troque a senha pelo perfil do Open WebUI |

## Limitações conhecidas

- A recusa de conteúdo sexual com menores depende das instruções do chat; o LLM padrão
  é abliterado e nem sempre recusa de forma firme. Não há bloqueio no código.
- A conferência da prévia pelo LLM ajuda, mas não substitui olhar a imagem.
- O LLM não tem acesso à internet além das buscas acima.
