@echo off
rem The LLM on this computer, for the chat's LLM_BASE_URL=http://host.docker.internal:8000/v1
rem Reads the .env beside it, so the key, the name and the context match the chat's.
rem Measured on an RTX 3070 8 GB with 32 GB of RAM: about 30 tokens a second (README.md).
setlocal
cd /d "%~dp0"
if not exist .env (
    echo There is no .env here. Copy .env.example to .env and fill it in.
    pause
    exit /b 1
)
for /f "usebackq eol=# tokens=1,* delims==" %%a in (".env") do set "%%a=%%b"
if "%LLM_API_KEY%"=="" (
    echo LLM_API_KEY is empty in .env. Make one up: without it, any web page open in your
    echo browser could use this LLM.
    pause
    exit /b 1
)
rem What .env leaves empty, as the chat takes it.
if "%LLM_ALIAS%"=="" set "LLM_ALIAS=arthouse-llm"
if "%LLM_CTX%"=="" set "LLM_CTX=98304"
if "%CPU_MOE_LAYERS%"=="" set "CPU_MOE_LAYERS=40"
"%LLAMA_DIR%\llama-server.exe" -m "%MODEL_FILE%" --mmproj "%MMPROJ_FILE%" ^
    --alias "%LLM_ALIAS%" --api-key "%LLM_API_KEY%" --host 127.0.0.1 --port 8000 ^
    --jinja -ngl 99 --n-cpu-moe %CPU_MOE_LAYERS% -ot per_layer_token_embd=CPU -fa on ^
    -c %LLM_CTX% -np 1 -ctk q8_0 -ctv q8_0 -b 4096 -ub 4096 ^
    --cache-ram 0 --ctx-checkpoints 4 ^
    --reasoning-effort low --reasoning-budget 8192 ^
    --temp 1.0 --top-p 0.95 --top-k 20 --min-p 0
pause
