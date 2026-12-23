"""ISO country code -> the name stored on AnalyticsVisit.country.

Vercel tells us the visitor's country as a two-letter code; older rows hold the English names
ip-api.com returns ("Egypt", "United States"), so both sources must use the same spelling.
A code that is missing here is stored as the code itself.
"""

COUNTRY_NAMES = {
    # Arab world
    'EG': 'Egypt', 'SA': 'Saudi Arabia', 'AE': 'United Arab Emirates', 'KW': 'Kuwait', 'QA': 'Qatar',
    'BH': 'Bahrain', 'OM': 'Oman', 'YE': 'Yemen', 'IQ': 'Iraq', 'JO': 'Jordan', 'LB': 'Lebanon',
    'SY': 'Syria', 'PS': 'Palestine', 'LY': 'Libya', 'TN': 'Tunisia', 'DZ': 'Algeria', 'MA': 'Morocco',
    'SD': 'Sudan', 'SO': 'Somalia', 'MR': 'Mauritania', 'DJ': 'Djibouti', 'KM': 'Comoros',
    # Europe
    'GB': 'United Kingdom', 'IE': 'Ireland', 'FR': 'France', 'DE': 'Germany', 'NL': 'The Netherlands',
    'BE': 'Belgium', 'LU': 'Luxembourg', 'CH': 'Switzerland', 'AT': 'Austria', 'IT': 'Italy', 'ES': 'Spain',
    'PT': 'Portugal', 'SE': 'Sweden', 'NO': 'Norway', 'DK': 'Denmark', 'FI': 'Finland', 'IS': 'Iceland',
    'PL': 'Poland', 'CZ': 'Czechia', 'SK': 'Slovakia', 'HU': 'Hungary', 'RO': 'Romania', 'BG': 'Bulgaria',
    'GR': 'Greece', 'CY': 'Cyprus', 'MT': 'Malta', 'HR': 'Croatia', 'SI': 'Slovenia', 'RS': 'Serbia',
    'BA': 'Bosnia and Herzegovina', 'ME': 'Montenegro', 'MK': 'North Macedonia', 'AL': 'Albania',
    'XK': 'Kosovo', 'EE': 'Estonia', 'LV': 'Latvia', 'LT': 'Lithuania', 'UA': 'Ukraine', 'MD': 'Moldova',
    'BY': 'Belarus', 'RU': 'Russia',
    # Americas
    'US': 'United States', 'CA': 'Canada', 'MX': 'Mexico', 'BR': 'Brazil', 'AR': 'Argentina', 'CL': 'Chile',
    'CO': 'Colombia', 'PE': 'Peru', 'VE': 'Venezuela', 'EC': 'Ecuador', 'BO': 'Bolivia', 'PY': 'Paraguay',
    'UY': 'Uruguay', 'PA': 'Panama', 'CR': 'Costa Rica', 'GT': 'Guatemala', 'HN': 'Honduras',
    'SV': 'El Salvador', 'NI': 'Nicaragua', 'DO': 'Dominican Republic', 'CU': 'Cuba', 'JM': 'Jamaica',
    'PR': 'Puerto Rico', 'TT': 'Trinidad and Tobago',
    # Asia and Oceania
    'TR': 'Turkey', 'IR': 'Iran', 'IL': 'Israel', 'PK': 'Pakistan', 'IN': 'India', 'BD': 'Bangladesh',
    'LK': 'Sri Lanka', 'NP': 'Nepal', 'AF': 'Afghanistan', 'KZ': 'Kazakhstan', 'UZ': 'Uzbekistan',
    'AZ': 'Azerbaijan', 'AM': 'Armenia', 'GE': 'Georgia', 'CN': 'China', 'HK': 'Hong Kong', 'TW': 'Taiwan',
    'JP': 'Japan', 'KR': 'South Korea', 'MN': 'Mongolia', 'TH': 'Thailand', 'VN': 'Vietnam',
    'KH': 'Cambodia', 'LA': 'Laos', 'MM': 'Myanmar', 'MY': 'Malaysia', 'SG': 'Singapore',
    'ID': 'Indonesia', 'PH': 'Philippines', 'BN': 'Brunei', 'MV': 'Maldives', 'AU': 'Australia',
    'NZ': 'New Zealand',
    # Africa
    'NG': 'Nigeria', 'GH': 'Ghana', 'KE': 'Kenya', 'ET': 'Ethiopia', 'TZ': 'Tanzania', 'UG': 'Uganda',
    'RW': 'Rwanda', 'SN': 'Senegal', 'CI': 'Ivory Coast', 'CM': 'Cameroon', 'ML': 'Mali', 'NE': 'Niger',
    'TD': 'Chad', 'ZA': 'South Africa', 'ZW': 'Zimbabwe', 'ZM': 'Zambia', 'MZ': 'Mozambique',
    'AO': 'Angola', 'NA': 'Namibia', 'BW': 'Botswana', 'MU': 'Mauritius', 'MG': 'Madagascar',
    'ER': 'Eritrea', 'SS': 'South Sudan', 'CD': 'DR Congo',
}


def country_name(code):
    """"eg" -> "Egypt". '' for a missing code or Cloudflare/Vercel's "unknown" markers."""
    code = (code or '').strip().upper()
    if len(code) != 2 or not code.isalnum() or code in ('XX', 'T1'):
        return ''
    return COUNTRY_NAMES.get(code, code)
