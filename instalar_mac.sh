#!/bin/bash
# Instala a Calculadora CBS/IBS/IS no Mac: programa em ~/Calculadora e atalho "Calculadora" na Mesa.
# Pode rodar de novo para atualizar.
set -e
ZIP=https://github.com/rafagsanches-cloud/blank-app/archive/refs/heads/claude/modest-wozniak-t1hxpf.zip
DEST="$HOME/Calculadora"

if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  echo "❌ Precisa do Python 3.10 ou mais novo. Instale em https://www.python.org/downloads/ e rode este comando de novo."
  exit 1
fi

echo "⬇️  Baixando o programa..."
TMP=$(mktemp -d)
curl -fsSL -o "$TMP/c.zip" "$ZIP"
unzip -q "$TMP/c.zip" -d "$TMP"
mkdir -p "$DEST"
cp -R "$TMP"/blank-app-*/. "$DEST"/
rm -rf "$TMP"

echo "📦 Instalando bibliotecas (1 a 3 minutos)..."
cd "$DEST"
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

# evita que o Streamlit pergunte e-mail na primeira execução
mkdir -p "$HOME/.streamlit"
[ -f "$HOME/.streamlit/credentials.toml" ] || printf '[general]\nemail = ""\n' > "$HOME/.streamlit/credentials.toml"

mkdir -p "$HOME/Desktop"
cat > "$HOME/Desktop/Calculadora.command" <<EOF
#!/bin/bash
cd "$DEST" && exec .venv/bin/streamlit run streamlit_app.py
EOF
chmod +x "$HOME/Desktop/Calculadora.command"

echo "✅ Pronto! Dê dois cliques em \"Calculadora\" na Mesa. Para fechar, feche a janela do Terminal."
