from fuzzywuzzy import fuzz, process

# Test verschillende matching scores
test_cases = [
    ("Elan Musk", "Elon Musk"),
    ("Larie Ellison", "Larry Ellison"),
    ("Jeff Bezoss", "Jeff Bezos"),
]

print("🔍 Fuzzy Matching Scores:\n")
print("-" * 60)

for wrong, correct in test_cases:
    # Test verschillende algoritmes
    ratio = fuzz.ratio(wrong.lower(), correct.lower())
    partial = fuzz.partial_ratio(wrong.lower(), correct.lower())
    token_sort = fuzz.token_sort_ratio(wrong.lower(), correct.lower())
    token_set = fuzz.token_set_ratio(wrong.lower(), correct.lower())
    
    print(f"'{wrong}' vs '{correct}':")
    print(f"  • ratio:           {ratio}%")
    print(f"  • partial_ratio:   {partial}%")
    print(f"  • token_sort:      {token_sort}%")
    print(f"  • token_set:       {token_set}%")
    print(f"  → Best score:      {max(ratio, partial, token_sort, token_set)}%")
    print()

print("-" * 60)
print("\n⚠️  Threshold = 85%, dus alles >= 85% wordt gematcht")
print("❌ 'Elan Musk' heeft maar 89% score, maar...")
print("🤔 Waarom werd het dan niet gevonden?")
