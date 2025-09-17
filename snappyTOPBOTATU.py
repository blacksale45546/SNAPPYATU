import asyncio
import logging
import json
import os
from datetime import datetime, timezone
from telegram import Bot
from telegram.ext import Application, CommandHandler
from web3 import Web3
import aiohttp

# Configuração de logging
logging.basicConfig(
    level=logging.INFO, 
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.FileHandler("bot_vendas.log"),
        logging.StreamHandler()
    ]
)

# Configurações do Bot
BSC_RPC = "https://bsc-dataseed.binance.org/"
w3 = Web3(Web3.HTTPProvider(BSC_RPC))

# Configurações do Token
TOKEN_CONTRACT = Web3.to_checksum_address("0x3a9e15b28E099708D0812E0843a9Ed70c508FB4b")
PAIR_ADDRESS = "0x7646c457a2c4d260f678f3126fa41e20bfdd1f95"
MIN_TOKENS = 3.0
TOKEN_SYMBOL = "🦊 SNAPPY 🦊"

# Configurações do Telegram
TOKEN_TELEGRAM = "8236971694:AAH4ip55uPQFDrJZl7SYfugYkWNk1Iw8LjE"
CHAT_ID_FILE = "chat_id.json"
NOTIFICADOS_FILE = "notificados.json"

bot = Bot(token=TOKEN_TELEGRAM)

# ---------------- Variáveis globais ----------------
CHAT_IDS = set()
notificados = set()
vendas_hoje = 0
data_atual = datetime.now(timezone.utc).date()

# Endereços que indicam VENDA
VENDA_ADDRESSES = {
    "0x7646c457a2c4d260f678f3126fa41e20bfdd1f95",  # LP
    "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c",  # WBNB
    "0x10ed43c718714eb63d5aa57b78b54704e256024e",  # PancakeSwap Router
}
VENDA_ADDRESSES = {x.lower() for x in VENDA_ADDRESSES}

# ABI mínima
ABI = '''
[
    {
        "anonymous": false,
        "inputs": [
            {"indexed": true, "internalType": "address", "name": "from", "type": "address"},
            {"indexed": true, "internalType": "address", "name": "to", "type": "address"},
            {"indexed": false, "internalType": "uint256", "name": "value", "type": "uint256"}
        ],
        "name": "Transfer",
        "type": "event"
    },
    {
        "constant": true,
        "inputs": [{"name": "account", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "", "type": "uint256"}],
        "type": "function"
    },
    {
        "constant": true,
        "inputs": [],
        "name": "decimals",
        "outputs": [{"name": "", "type": "uint8"}],
        "type": "function"
    }
]
'''

contract = w3.eth.contract(address=TOKEN_CONTRACT, abi=ABI)

# ---------------- Persistência ----------------
def carregar_chat_ids():
    global CHAT_IDS
    if os.path.exists(CHAT_ID_FILE):
        with open(CHAT_ID_FILE, 'r') as f:
            data = json.load(f)
            CHAT_IDS.update(data.get('chat_ids', []))

def salvar_chat_ids():
    with open(CHAT_ID_FILE, 'w') as f:
        json.dump({'chat_ids': list(CHAT_IDS)}, f)

def carregar_notificados():
    global notificados
    if os.path.exists(NOTIFICADOS_FILE):
        with open(NOTIFICADOS_FILE, 'r') as f:
            data = json.load(f)
            notificados = set(data.get('notificados', []))

def salvar_notificados():
    with open(NOTIFICADOS_FILE, 'w') as f:
        json.dump({'notificados': list(notificados)}, f)

carregar_chat_ids()
carregar_notificados()

# ---------------- DexScreener ----------------
async def pegar_infos_token():
    url = f"https://api.dexscreener.com/latest/dex/pairs/bsc/{PAIR_ADDRESS}"
    timeout = aiohttp.ClientTimeout(total=10)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        try:
            async with session.get(url) as resp:
                if resp.status != 200:
                    return "N/A", "N/A", "N/A", "N/A"
                data = await resp.json()
                pair = data.get("pairs", [{}])[0]
                dex = pair.get("dexId", "N/A").capitalize()
                price = pair.get("priceUsd", None) or pair.get("priceNative", "N/A")
                marketcap = pair.get("marketCap") or pair.get("fdv")
                liquidity = pair.get("liquidity", {}).get("usd", "N/A")
                return dex, price, marketcap if marketcap else "N/A", liquidity
        except:
            return "N/A", "N/A", "N/A", "N/A"

# ---------------- Formatação ----------------
def formatar_numero(valor, tipo="valor"):
    try:
        if valor in (None, "N/A"):
            return "❓ N/A"
        valor_float = float(valor)
        if tipo == "price":
            return f"💰 ${valor_float:.8f}" if valor_float < 1 else f"💰 ${valor_float:,.4f}"
        elif tipo == "marketcap":
            if valor_float >= 1_000_000_000: return f"🚀 ${valor_float/1_000_000_000:.2f}B"
            if valor_float >= 1_000_000: return f"📈 ${valor_float/1_000_000:.2f}M"
            if valor_float >= 1_000: return f"💎 ${valor_float/1_000:.2f}K"
            return f"💰 ${valor_float:,.2f}"
        elif tipo == "liquidity":
            if valor_float >= 1_000_000: return f"🌊 ${valor_float/1_000_000:.2f}M"
            if valor_float >= 1_000: return f"💧 ${valor_float/1_000:.2f}K"
            return f"💧 ${valor_float:,.2f}"
        else:
            return f"📊 {valor_float:,.4f}"
    except:
        return "❓ N/A"

# ---------------- Monitoramento ----------------
async def processar_evento_venda(event):
    global vendas_hoje, notificados
    try:
        tx_hash = event["transactionHash"].hex()
        if tx_hash in notificados: return
        sender = event["args"]["from"].lower()
        receiver = event["args"]["to"].lower()
        raw_value = event["args"]["value"]
        try:
            decimals = contract.functions.decimals().call()
        except:
            decimals = 18
        amount = raw_value / (10 ** decimals)
        if amount >= MIN_TOKENS and receiver in VENDA_ADDRESSES:
            vendas_hoje += 1
            try:
                saldo_raw = contract.functions.balanceOf(Web3.to_checksum_address(sender)).call()
                saldo_restante = saldo_raw / (10 ** decimals)
            except:
                saldo_restante = 0
            dex, price, marketcap, liquidity = await pegar_infos_token()
            await enviar_notificacao_venda(tx_hash, sender, amount, saldo_restante, dex, price, marketcap, liquidity)
            notificados.add(tx_hash)
            salvar_notificados()
    except Exception as e:
        logging.error(f"Erro processando evento: {e}")

async def enviar_notificacao_venda(tx_hash, sender, amount, saldo_restante, dex, price, marketcap, liquidity):
    if not CHAT_IDS:
        return
    price_fmt = formatar_numero(price, "price")
    marketcap_fmt = formatar_numero(marketcap, "marketcap")
    liquidity_fmt = formatar_numero(liquidity, "liquidity")
    if amount >= 100000: emoji, nivel = "🔥🔥🔥", "MEGA VENDA"
    elif amount >= 50000: emoji, nivel = "🔥🔥", "GRANDE VENDA"
    elif amount >= 10000: emoji, nivel = "🔥", "VENDA MÉDIA"
    else: emoji, nivel = "📉", "VENDA PEQUENA"
    link_bsc = f"https://bscscan.com/tx/{tx_hash}"
    timestamp = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    mensagem = (
        f"{emoji} *{nivel} DETECTADA!* {emoji}\n\n"
        f"⏰ *Horário:* `{timestamp}`\n"
        f"📊 *Quantidade:* `{amount:,.2f}` {TOKEN_SYMBOL}\n\n"
        f"👤 *Vendedor:*\n`{sender}`\n\n"
        f"💼 *Saldo Restante:* `{saldo_restante:,.2f}` {TOKEN_SYMBOL}\n\n"
        f"💲 *Preço:* {price_fmt}\n"
        f"💰 *MarketCap:* {marketcap_fmt}\n"
        f"🌊 *Liquidez:* {liquidity_fmt}\n\n"
        f"📈 *DEX:* {dex}\n"
        f"🛠️ [Ver no BscScan]({link_bsc})"
    )
    for chat_id in CHAT_IDS:
        try:
            await bot.send_photo(chat_id=chat_id, photo="https://carder.top/imagens/1758045715159-13409920.jpg", caption=mensagem, parse_mode="Markdown")
        except Exception as e:
            logging.error(f"Erro enviando mensagem para {chat_id}: {e}")

async def monitorar():
    try:
        event_filter = contract.events.Transfer.create_filter(from_block="latest")
    except Exception as e:
        logging.error(f"Erro criando filtro: {e}")
        return
    while True:
        for event in event_filter.get_new_entries():
            await processar_evento_venda(event)
        await asyncio.sleep(3)

# ---------------- Comando /start ----------------
async def start(update, context):
    chat_id = update.effective_chat.id
    if chat_id not in CHAT_IDS:
        CHAT_IDS.add(chat_id)
        salvar_chat_ids()
    await context.bot.send_message(chat_id=chat_id, text="Bot ativado e pronto para monitorar vendas!")

# ---------------- Main ----------------
def main():
    logging.info("Bot iniciado. Monitorando vendas...")
    app = Application.builder().token(TOKEN_TELEGRAM).build()
    app.add_handler(CommandHandler("start", start))

    # Criar loop de eventos explícito
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.create_task(monitorar())

    # Rodar o polling do bot dentro do loop
    loop.run_until_complete(app.run_polling())

if __name__ == "__main__":
    main()
