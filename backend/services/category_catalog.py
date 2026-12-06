"""
Market Lens — eBay USA (EBAY_US) Multi-Category & Subcategory Catalog
Supports Category -> Subcategory selection across all major eBay USA verticals,
while preserving Home & Kitchen as the default commercial starter vertical.
"""
from typing import Any, Dict, List, Optional, Tuple

EBAY_US_CATEGORY_CATALOG: List[Dict[str, Any]] = [
    {
        "category_id": "11700",
        "name": "Home & Garden (Home & Kitchen)",
        "subcategories": [
            {"category_id": "20625", "name": "Kitchen, Dining & Bar", "seeds": ["stainless steel kitchen organizer", "silicone cooking utensils set", "garlic press vegetable chopper"]},
            {"category_id": "20667", "name": "Small Kitchen Appliances", "seeds": ["air fryer silicone liners", "electric kettle gooseneck", "portable mini blender"]},
            {"category_id": "20628", "name": "Cookware", "seeds": ["cast iron skillet cookware", "nonstick frying pan set", "stainless steel stock pot"]},
            {"category_id": "25464", "name": "Bakeware", "seeds": ["nonstick baking sheet set", "silicone baking mat", "cake pan springform set"]},
            {"category_id": "43510", "name": "Kitchen Storage & Organization", "seeds": ["glass food storage containers", "bamboo drawer organizer kitchen", "spice rack organizer countertop"]},
            {"category_id": "20635", "name": "Kitchen Tools & Gadgets", "seeds": ["digital meat thermometer kitchen", "mandoline vegetable slicer", "oil dispenser bottle glass"]},
            {"category_id": "20637", "name": "Dinnerware & Serveware", "seeds": ["ceramic dinnerware set", "serving tray bamboo", "salad bowl set stainless"]},
            {"category_id": "20648", "name": "Flatware, Knives & Cutlery", "seeds": ["chef knife set stainless", "steak knife set block", "flatware silverware set"]},
            {"category_id": "20650", "name": "Glassware & Drinkware", "seeds": ["insulated tumbler stainless steel", "double wall coffee glass", "water bottle insulated"]},
            {"category_id": "20670", "name": "Coffee, Tea & Espresso Makers", "seeds": ["espresso coffee grinder", "pour over coffee dripper", "milk frother handheld"]},
            {"category_id": "20697", "name": "Lamps, Lighting & Ceiling Fans", "seeds": ["led under cabinet kitchen light", "motion sensor closet light", "table lamp modern bedside"]},
            {"category_id": "20444", "name": "Bedding", "seeds": ["microfiber bed sheet set", "bamboo cooling pillowcase", "mattress protector waterproof"]},
            {"category_id": "26677", "name": "Bath", "seeds": ["bathroom shower caddy organizer", "memory foam bath mat", "microfiber bath towel set"]},
            {"category_id": "43502", "name": "Home Organization", "seeds": ["under sink kitchen organizer", "closet storage bins foldable", "over door organizer rack"]},
            {"category_id": "115993", "name": "Vacuum Cleaners & Floor Care", "seeds": ["cordless stick vacuum cleaner", "steam mop hard floor", "replacement hepa vacuum filter"]},
            {"category_id": "10033", "name": "Home Decor", "seeds": ["floating wall shelves wood", "frameless wall mirror", "artificial indoor plant decor"]},
            {"category_id": "299", "name": "Household Supplies & Cleaning", "seeds": ["microfiber cleaning cloths pack", "electric spin scrubber brush", "laundry detergent organizer"]},
        ],
    },
    {
        "category_id": "293",
        "name": "Consumer Electronics",
        "subcategories": [
            {"category_id": "112529", "name": "Headphones & Earbuds", "seeds": ["wireless bluetooth earbuds noise cancelling", "over ear studio headphones", "usb c wired earphones"]},
            {"category_id": "9355", "name": "Cell Phones & Smartphones", "seeds": ["unlocked smartphone android", "rugged smartphone waterproof"]},
            {"category_id": "20349", "name": "Cell Phone Accessories", "seeds": ["magsafe wireless car charger", "braided usb c fast charging cable", "tempered glass screen protector"]},
            {"category_id": "14969", "name": "Home Audio & Speakers", "seeds": ["portable bluetooth speaker waterproof", "soundbar home theater compact", "desktop studio monitor speaker"]},
            {"category_id": "175759", "name": "Smart Home & Surveillance", "seeds": ["wifi smart plug outlet pack", "indoor security camera wifi", "smart door lock keypad"]},
            {"category_id": "31388", "name": "Digital Cameras & Photo", "seeds": ["4k action camera waterproof", "ring light tripod stand", "sdxc memory card 128gb"]},
        ],
    },
    {
        "category_id": "26395",
        "name": "Health & Beauty",
        "subcategories": [
            {"category_id": "11863", "name": "Skin Care", "seeds": ["hyaluronic acid facial serum", "vitamin c face moisturizer", "sunscreen spf 50 facial"]},
            {"category_id": "31786", "name": "Hair Care & Styling", "seeds": ["ionic hair dryer brush", "keratin hair mask treatment", "ceramic flat iron straightener"]},
            {"category_id": "11854", "name": "Makeup", "seeds": ["waterproof mascara lengthening", "makeup brush set travel", "setting spray matte finish"]},
            {"category_id": "11776", "name": "Oral Care", "seeds": ["electric toothbrush replacement heads", "water flosser cordless", "whitening toothpaste enamel"]},
            {"category_id": "180959", "name": "Vitamins & Supplements", "seeds": ["magnesium glycinate capsules", "collagen peptides powder", "electrolyte hydration packets"]},
        ],
    },
    {
        "category_id": "888",
        "name": "Sporting Goods",
        "subcategories": [
            {"category_id": "15273", "name": "Fitness, Running & Yoga", "seeds": ["resistance bands workout set", "non slip yoga mat thick", "adjustable dumbbell set"]},
            {"category_id": "7294", "name": "Cycling", "seeds": ["rechargeable bike headlight led", "bike phone mount handlebar", "padded cycling shorts"]},
            {"category_id": "159043", "name": "Outdoor Sports & Camping", "seeds": ["camping lantern rechargeable led", "insulated hydration backpack", "folding camping chair lightweight"]},
            {"category_id": "1492", "name": "Fishing", "seeds": ["tackle box organizer waterproof", "braided fishing line 300yd", "fishing pliers stainless steel"]},
            {"category_id": "1513", "name": "Golf", "seeds": ["golf rangefinder slope laser", "golf training mat practice", "golf headcover magnetic"]},
        ],
    },
    {
        "category_id": "1281",
        "name": "Pet Supplies",
        "subcategories": [
            {"category_id": "20742", "name": "Dog Supplies", "seeds": ["no pull dog harness reflective", "automatic dog water fountain", "washable dog bed orthopedic"]},
            {"category_id": "20738", "name": "Cat Supplies", "seeds": ["cat water fountain stainless steel", "interactive cat toy feather", "cat litter mat waterproof"]},
            {"category_id": "20754", "name": "Fish & Aquariums", "seeds": ["aquarium heater submersible adjustable", "aquarium sponge filter quiet", "led aquarium plant light"]},
        ],
    },
    {
        "category_id": "220",
        "name": "Toys & Hobbies",
        "subcategories": [
            {"category_id": "19006", "name": "Building Toys", "seeds": ["magnetic tiles building blocks", "stem building kit kids"]},
            {"category_id": "2562", "name": "RC & Control Line", "seeds": ["rc rock crawler truck 4x4", "mini drone kids indoor"]},
            {"category_id": "233", "name": "Board & Card Games", "seeds": ["family strategy board game", "waterproof playing cards deck"]},
            {"category_id": "11731", "name": "Educational Toys", "seeds": ["montessori wooden sensory toy", "kids microscope science kit"]},
        ],
    },
    {
        "category_id": "6000",
        "name": "eBay Motors (Parts & Accessories)",
        "subcategories": [
            {"category_id": "33560", "name": "Car & Truck Parts", "seeds": ["obd2 scanner diagnostic tool", "led headlight bulbs h11", "cabin air filter activated carbon"]},
            {"category_id": "33694", "name": "Interior Accessories", "seeds": ["all weather rubber floor mats", "car seat gap filler organizer", "windshield sun shade foldable"]},
            {"category_id": "179476", "name": "Car Care & Detailing", "seeds": ["microfiber car drying towel", "foam cannon pressure washer", "car interior detailing brush set"]},
        ],
    },
    {
        "category_id": "11450",
        "name": "Clothing, Shoes & Accessories",
        "subcategories": [
            {"category_id": "1059", "name": "Men's Clothing", "seeds": ["moisture wicking athletic t shirt", "mens fleece jogger pants", "merino wool hiking socks"]},
            {"category_id": "15724", "name": "Women's Shoes", "seeds": ["womens walking sneakers lightweight", "womens arch support sandals"]},
            {"category_id": "93427", "name": "Men's Shoes", "seeds": ["mens running shoes breathable", "mens slip on loafers casual"]},
            {"category_id": "169291", "name": "Bags & Accessories", "seeds": ["anti theft travel backpack usb", "rfid blocking leather wallet", "polarized sunglasses uv400"]},
        ],
    },
    {
        "category_id": "12576",
        "name": "Business, Office & Industrial",
        "subcategories": [
            {"category_id": "25298", "name": "Office Supplies", "seeds": ["thermal shipping label printer", "ergonomic laptop stand aluminum", "4x6 thermal shipping labels"]},
            {"category_id": "11874", "name": "Restaurant & Food Service", "seeds": ["stainless steel food pan lid", "digital kitchen scale commercial"]},
        ],
    },
    {
        "category_id": "14339",
        "name": "Crafts",
        "subcategories": [
            {"category_id": "160668", "name": "Sewing & Fabric", "seeds": ["rotary fabric cutter mat set", "sewing thread assortment spools"]},
            {"category_id": "11788", "name": "Art Supplies", "seeds": ["acrylic paint markers brush tip", "watercolor sketchbook heavyweight"]},
        ],
    },
    {
        "category_id": "2984",
        "name": "Baby",
        "subcategories": [
            {"category_id": "20400", "name": "Baby Feeding", "seeds": ["silicone baby suction plates", "insulated baby bottle warmer"]},
            {"category_id": "100223", "name": "Baby Gear & Safety", "seeds": ["baby monitor camera night vision", "magnetic cabinet safety locks"]},
        ],
    },
    {
        "category_id": "281",
        "name": "Jewelry & Watches",
        "subcategories": [
            {"category_id": "31387", "name": "Wristwatches", "seeds": ["waterproof digital sport watch", "stainless steel automatic watch"]},
            {"category_id": "261990", "name": "Fashion Jewelry", "seeds": ["sterling silver pendant necklace", "stainless steel hoop earrings"]},
        ],
    },
]

_CATEGORIES_BY_ID: Dict[str, Dict[str, Any]] = {}
_SUBCATEGORIES_BY_ID: Dict[str, Dict[str, Any]] = {}
for _cat in EBAY_US_CATEGORY_CATALOG:
    _CATEGORIES_BY_ID[_cat["category_id"]] = _cat
    for _sub in _cat["subcategories"]:
        _SUBCATEGORIES_BY_ID[_sub["category_id"]] = {
            **_sub,
            "parent_category_id": _cat["category_id"],
            "parent_category_name": _cat["name"],
        }


def get_all_root_category_ids() -> List[str]:
    return [c["category_id"] for c in EBAY_US_CATEGORY_CATALOG]


def get_category_tree_payload() -> Dict[str, Any]:
    """Return structured Category -> Subcategory options for frontend dropdowns."""
    flat_subcategories: List[Dict[str, str]] = []
    categories_out: List[Dict[str, Any]] = []
    for cat in EBAY_US_CATEGORY_CATALOG:
        subs = [
            {"category_id": s["category_id"], "name": s["name"]}
            for s in cat["subcategories"]
        ]
        categories_out.append({
            "category_id": cat["category_id"],
            "name": cat["name"],
            "subcategories": subs,
        })
        for s in subs:
            flat_subcategories.append({
                "category_id": s["category_id"],
                "name": f"{cat['name']} > {s['name']}",
                "parent_category_id": cat["category_id"],
            })

    return {
        "marketplace": "EBAY_US",
        "category_tree_id": "0",
        "categories": categories_out,
        "subcategories_flat": flat_subcategories,
    }


def resolve_category_label(category_id: Optional[str], subcategory_id: Optional[str] = None) -> str:
    if subcategory_id and subcategory_id in _SUBCATEGORIES_BY_ID:
        sub = _SUBCATEGORIES_BY_ID[subcategory_id]
        return f"{sub['parent_category_name']} > {sub['name']}"
    if category_id and category_id in _CATEGORIES_BY_ID:
        return _CATEGORIES_BY_ID[category_id]["name"]
    if category_id and category_id in _SUBCATEGORIES_BY_ID:
        return _SUBCATEGORIES_BY_ID[category_id]["name"]
    if category_id:
        return f"Category {category_id}"
    return "All eBay USA Categories"


def get_seeds_for_selection(
    category_id: Optional[str] = None,
    subcategory_id: Optional[str] = None,
) -> List[Tuple[str, str]]:
    """
    Return curated (seed_query, category_id) pairs for 100 Winning Products
    matching the selected Category and/or Subcategory (or all categories when empty).
    """
    seeds: List[Tuple[str, str]] = []

    if subcategory_id and subcategory_id != "all":
        sub = _SUBCATEGORIES_BY_ID.get(subcategory_id)
        if sub:
            for q in sub["seeds"]:
                seeds.append((q, sub["category_id"]))
            return seeds
        # Custom/dynamic subcategory ID chosen from live Taxonomy API
        cat_label = resolve_category_label(category_id, subcategory_id)
        return [("best seller new", subcategory_id), ("popular", subcategory_id), (cat_label.split(">")[-1].strip(), subcategory_id)]

    if category_id and category_id != "all":
        cat = _CATEGORIES_BY_ID.get(category_id)
        if cat:
            for sub in cat["subcategories"]:
                for q in sub["seeds"]:
                    seeds.append((q, sub["category_id"]))
            return seeds
        return [("popular new", category_id), ("top rated", category_id)]

    # All categories (round-robin across top sub-niches)
    max_subs = max(len(c["subcategories"]) for c in EBAY_US_CATEGORY_CATALOG)
    for idx in range(max_subs):
        for cat in EBAY_US_CATEGORY_CATALOG:
            if idx < len(cat["subcategories"]):
                sub = cat["subcategories"][idx]
                seeds.append((sub["seeds"][0], sub["category_id"]))
    return seeds
