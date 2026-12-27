"""Addresses, endpoints and parameters. Every address was read from docs.benqi.fi or from a contract call; see docs/DECISIONS.md."""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(DATA, "cache")

# Free public endpoints, no key. Requests are spread over the hosts, each with its own minimum gap in seconds.
RPCS = [("https://api.avax.network/ext/bc/C/rpc", 1.2),
        ("https://avalanche-mainnet.gateway.tenderly.co", 0.7),
        ("https://avalanche.api.onfinality.io/public/ext/bc/C/rpc", 1.6)]
LOG_RPCS = [("https://avalanche-c-chain-rpc.publicnode.com", 0.15)]   # event logs over up to 50,000 blocks
SCANNED_TO = 103849999                                       # last block of the first download kept in .local (only used with BENQI_BACKFILL=1)
CCHAIN_ATOMIC = [("https://api.avax.network/ext/bc/C/avax", 1.2)]   # AVAX exported to the C-Chain and not claimed yet
PCHAIN = [("https://avalanche-p-chain-rpc.publicnode.com", 0.12), ("https://api.avax.network/ext/bc/P", 1.2)]
ROUTESCAN = "https://api.routescan.io/v2/network/mainnet/evm/43114/etherscan/api"
LLAMA = "https://api.llama.fi"
LLAMA_COINS = "https://coins.llama.fi"

START = "2022-02-01"                       # first day of the daily state series (sAVAX launched at the end of January 2022)
ZERO = "0x" + "0" * 40

SAVAX = "0x2b2c81e08f1af8835a78bb2a90ae924ace0ea4be"
SAVAX_FIRST_BLOCK = 9900000                # before the first Submitted event
COMPTROLLER = "0x486af39519b4dc9a7fccd318217352830e8ad9b4"
COMPTROLLER_FIRST_BLOCK = 3000000
QISAVAX = "0xf362fea9659cf036792c9cb02f8ff8198e21b4cb"
QIAVAX = "0x5c0401e81bc07ca70fad469b451682c0d747ef1c"
QI = "0x8729438eb15e2c8b576fcc6aecda6a148776c0f5"
VEQI = "0x7ee65fdc1c534a6b4f9ea2cc3ca9ac8d6c602abd"
IGNITE = "0xb71a820d80189073f69498010cb67bddae050633"
ISO_COMPTROLLER = "0xd7c4006d33da2a0a8525791ed212bbcd7aca763f"
WAVAX = "0xb31f66aa3c1e785363f0875a1b74e27b85fd66c7"
AVAX_USD_FEED = "0x0a77230d17318075983913bc2145db16c7366156"      # Chainlink AVAX / USD, 8 decimals

# Large single holders of sAVAX that are protocols, checked by symbol()/underlying calls in where.py
AAVE_V3_ASAVAX = "0x513c7e3a9c69ca3e22550ef58ac1c0088e918fff"
AAVE_V4_HUB = "0xd07369fae4a5bb13c9ce446b052c7867b1abdf6e"

UPGRADE_DAY = "2026-11-24"                 # new unstaking queue, StakedAvax implementation change
UPGRADE_BLOCK = 101247075
UPGRADE_TS = 1795514360                    # corrected from the block itself at run time
OLD_COOLDOWN, NEW_COOLDOWN = 1296000, 172800

# P-Chain reward owner of every delegation BENQI makes. Verified: its active stake equals Snowtrace's BENQI page to the AVAX.
BENQI_P_OWNER = "P-avax19zfygxaf59stehzedhxjesads0p5jdvfeedal0"
# P-Chain wallet that pays for that stake and gets it back when a term ends. AVAX waits here between two delegations. Checked on every run.
BENQI_P_STAKE = "P-avax1tnuesf6cqwnjw7fxjyk7lhch0vhf0v95wj5jvy"
# C-Chain wallet that takes AVAX out of the sAVAX contract for staking and brings it back. Compared with the contract's events on every run.
BENQI_C_WALLET = "0x565f0fe9715e3cb0df579f186c299d6707887e83"
AVAX_ASSET = "21e67317cbc4be2aeb00677ad6462778a8f52274b9d605df2591b23027a87dff"