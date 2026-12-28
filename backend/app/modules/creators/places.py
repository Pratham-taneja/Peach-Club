"""Indian cities under one name each, so a search for Mumbai also finds who wrote Bombay (docs/M8-DESIGN.md section 3).

Not a list of allowed cities: any other place is kept as the creator wrote it. The page suggests the same names
(``frontend/welcome/index.html``; a test keeps them equal), and the import of the creator list will use them too.
"""

from __future__ import annotations

# name | state | other names
_LIST = """
Agra | Uttar Pradesh
Ahmedabad | Gujarat | Amdavad
Ajmer | Rajasthan
Aligarh | Uttar Pradesh
Amravati | Maharashtra
Amritsar | Punjab
Aurangabad, Bihar | Bihar
Bareilly | Uttar Pradesh
Belagavi | Karnataka | Belgaum
Bengaluru | Karnataka | Bangalore, Bengaluru Urban
Bhopal | Madhya Pradesh
Bhubaneswar | Odisha | Bhubaneshwar
Bikaner | Rajasthan
Chandigarh | Chandigarh
Chennai | Tamil Nadu | Madras
Chhatrapati Sambhajinagar | Maharashtra | Sambhajinagar
Coimbatore | Tamil Nadu | Kovai
Cuttack | Odisha
Dehradun | Uttarakhand | Dehra Dun
Delhi | Delhi | New Delhi, Delhi NCR
Dhanbad | Jharkhand
Durgapur | West Bengal
Faridabad | Haryana
Gangtok | Sikkim
Ghaziabad | Uttar Pradesh
Goa | Goa
Gorakhpur | Uttar Pradesh
Greater Noida | Uttar Pradesh
Guntur | Andhra Pradesh
Gurugram | Haryana | Gurgaon
Guwahati | Assam | Gauhati
Gwalior | Madhya Pradesh
Haldwani | Uttarakhand
Hubballi | Karnataka | Hubli
Hyderabad | Telangana
Imphal | Manipur
Indore | Madhya Pradesh
Jabalpur | Madhya Pradesh
Jaipur | Rajasthan
Jalandhar | Punjab | Jullundur
Jammu | Jammu and Kashmir
Jamshedpur | Jharkhand | Tatanagar
Jodhpur | Rajasthan
Kanpur | Uttar Pradesh | Cawnpore
Kochi | Kerala | Cochin, Ernakulam
Kolhapur | Maharashtra
Kolkata | West Bengal | Calcutta
Kota | Rajasthan
Kozhikode | Kerala | Calicut
Leh | Ladakh
Lucknow | Uttar Pradesh
Ludhiana | Punjab
Madurai | Tamil Nadu
Mangaluru | Karnataka | Mangalore
Meerut | Uttar Pradesh
Mohali | Punjab | SAS Nagar
Moradabad | Uttar Pradesh
Mumbai | Maharashtra | Bombay
Mysuru | Karnataka | Mysore
Nagpur | Maharashtra
Nashik | Maharashtra | Nasik
Navi Mumbai | Maharashtra | New Bombay
Noida | Uttar Pradesh
Panaji | Goa | Panjim
Patiala | Punjab
Patna | Bihar
Prayagraj | Uttar Pradesh | Allahabad
Puducherry | Puducherry | Pondicherry
Pune | Maharashtra | Poona
Raipur | Chhattisgarh
Rajkot | Gujarat
Ranchi | Jharkhand
Rishikesh | Uttarakhand
Rourkela | Odisha
Salem | Tamil Nadu
Shillong | Meghalaya
Shimla | Himachal Pradesh | Simla
Siliguri | West Bengal
Srinagar | Jammu and Kashmir
Surat | Gujarat
Thane | Maharashtra
Thiruvananthapuram | Kerala | Trivandrum
Thrissur | Kerala | Trichur
Tiruchirappalli | Tamil Nadu | Trichy, Tiruchi
Udaipur | Rajasthan
Ujjain | Madhya Pradesh
Vadodara | Gujarat | Baroda
Varanasi | Uttar Pradesh | Banaras, Benares, Kashi
Vijayawada | Andhra Pradesh | Bezawada
Visakhapatnam | Andhra Pradesh | Vizag, Vishakhapatnam
Warangal | Telangana
"""


def _read() -> tuple[tuple[str, ...], dict[str, str]]:
    names: list[str] = []
    known: dict[str, str] = {}
    for line in _LIST.strip().splitlines():
        name, state, *others = (part.strip() for part in line.split("|"))
        names.append(name)
        for spelling in (name, *"".join(others).split(",")):
            if key := spelling.strip().casefold():
                known |= dict.fromkeys((key, f"{key}, {state.casefold()}", f"{key}, india"), name)
    known["aurangabad, maharashtra"] = "Chhatrapati Sambhajinagar"  # just "Aurangabad" could also be the one in Bihar
    return tuple(names), known


CITIES, _KNOWN = _read()


def city_name(typed: str) -> str:
    """Our name for this city, or the text itself."""
    return _KNOWN.get(typed.casefold(), typed)
