import aiohttp
from config import SUPABASE_URL, SUPABASE_ANON_KEY


# Nova Poshta status 3 ("Номер не знайдено") / 102: the waybill exists, but
# the parcel hasn't been scanned yet. Shown as NP_NO_DATA_YET, not as an error.
NP_NO_DATA_YET = "NP_NO_DATA_YET (not scanned yet)"


def np_status_text(np: dict) -> str:
    if np.get("no_data_yet") or str(np.get("status_code") or "") in ("3", "102"):
        return NP_NO_DATA_YET
    return str(np.get("status_raw") or np.get("status") or "—")


async def get_np_status(ttn: str) -> dict | None:
    if not SUPABASE_URL or not SUPABASE_ANON_KEY:
        return None
    url = f"{SUPABASE_URL}/functions/v1/nova-poshta-track"
    headers = {
        "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
        "Content-Type": "application/json",
    }
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json={"ttn": ttn}, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                return await resp.json()
    except Exception:
        return None
