"""Find the Ugandan district a vacancy is in, so posts are not all from Kampala."""
from __future__ import annotations

import re

NAMES = """Abim Adjumani Agago Alebtong Amolatar Amudat Amuria Amuru Apac Arua Budaka Bududa Bugiri
Bugweri Buhweju Buikwe Bukedea Bukomansimbi Bukwo Bulambuli Buliisa Bundibugyo Bunyangabu Bushenyi
Busia Butaleja Butambala Butebo Buvuma Buyende Dokolo Gomba Gulu Hoima Ibanda Iganga Isingiro Jinja
Kaabong Kabale Kabarole Kaberamaido Kagadi Kakumiro Kalaki Kalangala Kaliro Kalungu Kampala Kamuli
Kamwenge Kanungu Kapchorwa Kapelebyong Karenga Kasanda Kasese Katakwi Kayunga Kazo Kibaale Kiboga
Kibuku Kikuube Kiruhura Kiryandongo Kisoro Kitagwenda Kitgum Koboko Kole Kotido Kumi Kwania Kween
Kyankwanzi Kyegegwa Kyenjojo Kyotera Lamwo Lira Luuka Luwero Lwengo Lyantonde Madi-Okollo Manafwa
Maracha Masaka Masindi Mayuge Mbale Mbarara Mitooma Mityana Moroto Moyo Mpigi Mubende Mukono
Nabilatuk Nakapiripirit Nakaseke Nakasongola Namayingo Namisindwa Namutumba Napak Nebbi Ngora
Ntoroko Ntungamo Nwoya Obongi Omoro Otuke Oyam Pader Pakwach Pallisa Rakai Rubanda Rubirizi Rukiga
Rukungiri Rwampara Sembabule Serere Sheema Sironko Soroti Terego Tororo Wakiso Yumbe Zombo""".split()

# Towns and settlements that adverts name instead of their district.
ALIASES = {"entebbe": "Wakiso", "fort portal": "Kabarole", "nakivale": "Isingiro",
           "kyangwali": "Kikuube", "kyaka": "Kyegegwa", "bidibidi": "Yumbe",
           "ssembabule": "Sembabule", "luweero": "Luwero"}
LOOKUP = {**{n.lower(): n for n in NAMES}, **ALIASES}
PATTERN = re.compile(r"\b(" + "|".join(sorted(map(re.escape, LOOKUP), key=len, reverse=True)) + r")\b", re.I)


def district_of(*texts: str) -> str:
    """First text that names a district wins; within it, upcountry beats Kampala."""
    for text in texts:
        found = [LOOKUP[m.lower()] for m in PATTERN.findall(text or "")]
        if found:
            return next((d for d in found if d != "Kampala"), "Kampala")
    return ""
