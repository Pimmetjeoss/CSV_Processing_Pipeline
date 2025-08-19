# Enhanced fuzzy matching configuration
FUZZY_CONFIG = {
    # Thresholds per scenario
    "thresholds": {
        "auto_match": 95,      # Automatisch goedkeuren
        "review": 85,          # Naar review queue
        "reject": 85           # Onder dit = nieuwe record
    },
    
    # Weights voor verschillende algoritmes
    "algorithm_weights": {
        "ratio": 1.0,          # Standaard Levenshtein
        "partial_ratio": 1.2,  # Goed voor substrings
        "token_sort_ratio": 1.1,  # Goed voor andere volgorde
        "token_set_ratio": 1.3,   # Beste voor namen
    },
    
    # Special cases (exact replacements)
    "known_variations": {
        "elan musk": "elon musk",
        "jeff bezoss": "jeff bezos",
        "larie ellison": "larry ellison",
        "bil gates": "bill gates",
        "waren buffet": "warren buffett",
        "marc zuckerberg": "mark zuckerberg"
    },
    
    # Common typos patterns
    "typo_patterns": [
        ("ck", "k"),  # Marc -> Mark
        ("ph", "f"),  # Stephen -> Stefan
        ("ae", "a"),  # Michael -> Michal
        ("ie", "i"),  # Daniel -> Danial
        ("double_letters", "single"),  # Bezoss -> Bezos
    ]
}