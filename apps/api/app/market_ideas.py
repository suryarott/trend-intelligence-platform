"""The industries a client can pick at onboarding, and for each the product
ideas that belong to that market: what a seller in it sells, or would
plausibly add (a gym-equipment seller → protein powder, creatine).

app/market_watchlist.py turns the ideas of a client's industries into hidden
"market idea" products, so a trend about creatine is matched, scored and shown
as an opportunity for a gym client who has no creatine in the catalogue yet.

Hand-written starting lists, like CATEGORY_TAXONOMY ([ASSUMPTION], not curated
through a screen). Keys must match INDUSTRIES in apps/web/app/onboarding/page.tsx;
every category must be in app/llm.py's CATEGORY_TAXONOMY. Each entry is
(name, category, description); the description is what gets embedded and
compared with trends, so it names the use and the buyer, not just the product.
"""

INDUSTRY_IDEAS: dict[str, list[tuple[str, str, str]]] = {
    "Fitness & Gym Equipment": [
        ("Protein powder", "fitness_wellness", "Whey and plant protein powder for muscle recovery and gym nutrition"),
        ("Creatine powder", "fitness_wellness", "Creatine monohydrate supplement powder for strength, power and gym performance"),
        ("Pre-workout supplement", "fitness_wellness", "Pre-workout energy powder with caffeine and amino acids for gym sessions"),
        ("Resistance bands", "fitness_wellness", "Elastic resistance band set for home workouts, mobility and strength training"),
        ("Exercise and yoga mat", "fitness_wellness", "Non-slip exercise mat for yoga, pilates and floor workouts"),
        ("Foam roller and massage gun", "fitness_wellness", "Foam roller and percussion massage gun for muscle recovery after training"),
        ("Gym bag and shaker bottle", "fitness_wellness", "Gym duffel bag and protein shaker bottle for carrying gear to training"),
        ("Lifting straps, belts and gloves", "fitness_wellness", "Weightlifting wrist straps, lifting belts and workout gloves for heavy training"),
        ("Adjustable dumbbells and kettlebells", "fitness_wellness", "Adjustable dumbbell and kettlebell set for a compact home gym"),
        ("Fitness tracker", "fitness_wellness", "Wearable fitness tracker and smartwatch for workouts, heart rate and recovery"),
    ],
    "Health & Nutritional Supplements": [
        ("Protein powder", "fitness_wellness", "Whey and plant protein powder for muscle recovery and everyday nutrition"),
        ("Creatine powder", "fitness_wellness", "Creatine monohydrate supplement powder for strength and cognitive support"),
        ("Collagen peptides", "fitness_wellness", "Collagen peptide powder for skin, joint and hair health"),
        ("Magnesium and sleep supplement", "fitness_wellness", "Magnesium glycinate and melatonin supplement for sleep and relaxation"),
        ("Electrolyte hydration powder", "food_beverage", "Electrolyte drink mix for hydration during exercise and hot weather"),
        ("Multivitamin gummies", "fitness_wellness", "Chewable gummy multivitamin and daily vitamin supplement"),
        ("Omega-3 fish oil", "fitness_wellness", "Omega-3 fish oil capsules for heart, brain and joint health"),
        ("Probiotic supplement", "fitness_wellness", "Probiotic capsules and gut health supplement for digestion"),
        ("Greens superfood powder", "food_beverage", "Greens and superfood powder drink mix with vegetables and adaptogens"),
        ("Meal replacement shake", "food_beverage", "Ready-to-drink protein shake and meal replacement for busy days"),
    ],
    "Outdoor & Sporting Equipment": [
        ("Camping tent", "outdoor", "Lightweight camping tent for backpacking and family camping trips"),
        ("Hiking backpack", "outdoor", "Hiking and trekking backpack with hydration support for day hikes"),
        ("Insulated water bottle", "outdoor", "Insulated stainless steel water bottle for hiking, sport and travel"),
        ("Trekking poles", "outdoor", "Collapsible trekking poles for hiking and trail walking"),
        ("Portable camping stove", "outdoor", "Compact portable camping stove and cookware for backpacking"),
        ("Sleeping bag and pad", "outdoor", "Sleeping bag and sleeping pad for camping in cold weather"),
        ("Headlamp and camp lighting", "outdoor", "Rechargeable headlamp and lantern for camping and night hiking"),
        ("Pickleball paddles", "outdoor", "Pickleball paddle and ball set for recreational racket sport"),
        ("Cycling accessories", "outdoor", "Bike lights, helmets and phone mounts for commuting and cycling"),
        ("Cooler and picnic gear", "outdoor", "Insulated cooler and picnic gear for beach days and tailgating"),
    ],
    "Apparel & Footwear": [
        ("Activewear leggings", "apparel", "High-waisted workout leggings and activewear sets for training and everyday wear"),
        ("Oversized hoodie", "apparel", "Oversized fleece hoodie and loungewear for casual everyday wear"),
        ("Running shoes", "footwear", "Cushioned running shoes for road running and training"),
        ("Trail running shoes", "footwear", "Grippy trail running shoes for hiking and off-road running"),
        ("Everyday sneakers", "footwear", "Minimalist leather and canvas sneakers for casual wear"),
        ("Slide sandals", "footwear", "Cushioned slide sandals and recovery slides for after workouts"),
        ("Compression socks", "apparel", "Compression socks for running, recovery and long travel days"),
        ("Sports bra", "apparel", "Supportive sports bra for running and high-impact workouts"),
        ("Puffer jacket", "apparel", "Lightweight insulated puffer jacket for cold weather"),
        ("Linen summer clothing", "apparel", "Breathable linen shirts and summer clothing for hot weather"),
    ],
    "Consumer Electronics": [
        ("Wireless earbuds", "tech_accessories", "True wireless earbuds with noise cancelling for music and calls"),
        ("Power bank", "tech_accessories", "Portable power bank and fast charger for phones and laptops"),
        ("Phone case", "tech_accessories", "Protective phone case and screen protector for the latest smartphones"),
        ("Wireless charger", "tech_accessories", "Magnetic wireless charging pad and stand for phones and earbuds"),
        ("Bluetooth speaker", "tech_accessories", "Portable waterproof Bluetooth speaker for outdoors and parties"),
        ("Smartwatch band", "tech_accessories", "Replacement smartwatch bands and straps for fitness watches"),
        ("Laptop stand and sleeve", "tech_accessories", "Ergonomic laptop stand and padded sleeve for remote work"),
        ("USB-C hub and cables", "tech_accessories", "USB-C hub, docking station and braided charging cables"),
        ("Mechanical keyboard", "tech_accessories", "Mechanical keyboard and desk setup accessories for gaming and typing"),
        ("Ring light and webcam", "tech_accessories", "Ring light, webcam and microphone for streaming and video calls"),
    ],
    "Home Goods & Furniture": [
        ("Scented candles", "home", "Scented soy candles and home fragrance for cozy living spaces"),
        ("Throw blankets", "home", "Soft knit throw blanket and cushions for sofas and bedrooms"),
        ("Kitchen gadgets", "home", "Practical kitchen gadgets and air fryer accessories for home cooking"),
        ("Storage and organizers", "home", "Storage baskets, shelves and closet organizers for small spaces"),
        ("Glass food containers", "home", "Glass meal prep containers and food storage sets"),
        ("Bedding set", "home", "Cooling bedding set, sheets and pillows for better sleep"),
        ("Smart LED lighting", "home", "Smart LED light strips and lamps for ambient room lighting"),
        ("Wall art and decor", "home", "Framed wall art, mirrors and home decor for living rooms"),
        ("Desk and home office accessories", "home", "Desk organizers, standing desk mats and home office accessories"),
        ("Coffee and tea accessories", "home", "Pour-over coffee makers, kettles and tea accessories for home brewing"),
    ],
    "Beauty & Personal Care": [
        ("Vitamin C serum", "beauty_personal_care", "Vitamin C face serum for brightening and skincare routines"),
        ("Retinol cream", "beauty_personal_care", "Retinol night cream and anti-aging skincare treatment"),
        ("Sunscreen SPF", "beauty_personal_care", "Daily facial sunscreen SPF 50 for sun protection"),
        ("Lip oil and balm", "beauty_personal_care", "Tinted lip oil, lip balm and lip care products"),
        ("Hair growth oil", "beauty_personal_care", "Rosemary hair growth oil and scalp treatment for thinning hair"),
        ("Gua sha and facial tools", "beauty_personal_care", "Gua sha stone, face roller and facial massage tools"),
        ("Sheet masks", "beauty_personal_care", "Hydrating sheet masks and face masks for skincare routines"),
        ("Body scrub and lotion", "beauty_personal_care", "Exfoliating body scrub, body butter and moisturizing lotion"),
        ("Electric toothbrush and whitening", "beauty_personal_care", "Electric toothbrush and teeth whitening kit for oral care"),
        ("Hair styling tools", "beauty_personal_care", "Hair dryer, curling iron and heatless curlers for styling"),
    ],
    "Pet Supplies": [
        ("Orthopedic dog bed", "pet_supplies", "Orthopedic memory foam dog bed for joint relief and large breeds"),
        ("Slow feeder bowl", "pet_supplies", "Slow feeder dog bowl and puzzle feeder to prevent fast eating"),
        ("Cat toys", "pet_supplies", "Interactive cat toys, wand toys and catnip for indoor cats"),
        ("Pet grooming brush", "pet_supplies", "Pet grooming brush, deshedding tool and nail clippers"),
        ("Dog harness and leash", "pet_supplies", "No-pull dog harness, leash and collar for walks"),
        ("Automatic pet feeder", "pet_supplies", "Automatic pet feeder and water fountain for cats and dogs"),
        ("Cat litter and litter mat", "pet_supplies", "Clumping cat litter, litter box and litter mat"),
        ("Dog chews and treats", "pet_supplies", "Natural dog chews, training treats and calming supplements"),
    ],
    "Food & Beverage": [
        ("Specialty coffee", "food_beverage", "Whole bean specialty coffee, espresso roasts and single-origin beans"),
        ("Functional beverages", "food_beverage", "Ready-to-drink functional beverages for energy, focus and hydration"),
        ("Healthy snacks", "food_beverage", "High-protein, low-sugar snacks and better-for-you snack foods"),
        ("Meal kits and meal prep", "food_beverage", "Meal kits and prepared meal ingredients for convenient home cooking"),
        ("Hot sauces and condiments", "food_beverage", "Small-batch hot sauces, seasoning blends and specialty condiments"),
    ],
    "Toys & Games": [
        ("Building and construction toys", "other", "Building block sets and construction toys for creative play"),
        ("Educational STEM toys", "other", "Hands-on science, technology and educational toys for children"),
        ("Board games and puzzles", "other", "Family board games, strategy games and jigsaw puzzles"),
        ("Collectible toys and figures", "other", "Collectible action figures, character toys and display models"),
        ("Outdoor play toys", "other", "Outdoor play equipment, ride-on toys and active games for kids"),
    ],
    "Baby & Kids Products": [
        ("Strollers and travel systems", "other", "Baby strollers, travel systems and lightweight pushchairs"),
        ("Car seats and boosters", "other", "Infant car seats, convertible seats and child booster seats"),
        ("Baby monitors", "tech_accessories", "Video and smart baby monitors with audio and room monitoring"),
        ("Nursery furniture and bedding", "home", "Cribs, nursery furniture and bedding for babies and toddlers"),
        ("Kids clothing and shoes", "apparel", "Everyday clothing, pajamas and shoes for babies and children"),
    ],
    "Jewelry & Accessories": [
        ("Fine and fashion jewelry", "accessories", "Everyday fine jewelry, gold-plated pieces and fashion jewelry"),
        ("Watches", "accessories", "Analog and digital wristwatches for everyday wear and gifting"),
        ("Handbags and wallets", "accessories", "Handbags, purses and wallets for everyday use"),
        ("Sunglasses and eyewear", "accessories", "Fashion sunglasses and eyewear frames for daily wear"),
        ("Hair accessories", "accessories", "Hair clips, headbands and accessories for styling"),
    ],
    "Automotive & Motorcycle": [
        ("Car phone mounts and chargers", "tech_accessories", "Vehicle phone mounts, wireless chargers and charging adapters"),
        ("Dash cameras", "tech_accessories", "Dash cameras and driving recorders for cars and trucks"),
        ("Car care and detailing", "other", "Car wash, detailing and interior care products for vehicle owners"),
        ("Motorcycle riding gear", "apparel", "Protective motorcycle jackets, gloves and riding apparel"),
        ("Automotive accessories", "other", "Practical interior and exterior accessories for cars and trucks"),
    ],
    "Office & Business Supplies": [
        ("Desk organization", "home", "Desk organizers, monitor stands and workspace storage"),
        ("Printers and office technology", "tech_accessories", "Small office printers, scanners and related technology"),
        ("Pens and stationery", "other", "Writing instruments, notebooks and everyday stationery"),
        ("Shipping and packaging supplies", "other", "Mailers, boxes, labels and packaging supplies for small businesses"),
        ("Ergonomic office accessories", "home", "Ergonomic desk accessories for comfortable office work"),
    ],
    "Travel & Luggage": [
        ("Carry-on luggage", "accessories", "Cabin-size rolling luggage and carry-on suitcases for air travel"),
        ("Travel backpacks", "accessories", "Travel backpacks with organization for weekend and longer trips"),
        ("Packing organizers", "accessories", "Packing cubes and travel organizers for luggage"),
        ("Travel adapters and power", "tech_accessories", "Universal travel adapters and portable charging accessories"),
        ("Travel comfort accessories", "accessories", "Travel pillows, eye masks and comfort accessories for long trips"),
    ],
    "Tools & Home Improvement": [
        ("Power tools", "other", "Cordless drills, drivers and power tools for home projects"),
        ("Hand tools and tool sets", "other", "Hand tool kits and household tool sets for repairs"),
        ("Smart home security", "tech_accessories", "Smart doorbells, cameras and home security devices"),
        ("Lighting and electrical", "home", "Home lighting, fixtures and basic electrical accessories"),
        ("Storage and garage organization", "home", "Garage shelving, tool storage and home organization systems"),
    ],
    "Arts, Crafts & Hobbies": [
        ("Art and drawing supplies", "other", "Drawing, painting and art supplies for hobbyists and creators"),
        ("Yarn and knitting supplies", "other", "Yarn, knitting needles and crochet supplies for craft projects"),
        ("Sewing and fabric crafts", "other", "Sewing tools, fabric and accessories for home craft projects"),
        ("Model kits and hobby tools", "other", "Scale model kits and tools for hobby builders"),
        ("DIY craft kits", "other", "Do-it-yourself craft kits for creative projects and gifting"),
    ],
}

INDUSTRIES: list[str] = list(INDUSTRY_IDEAS)

# What a shopper would search for, where the idea's name bundles several things.
# Everything else searches by its own name, lowercased.
SEARCH_QUERY_OVERRIDES = {
    "Exercise and yoga mat": "yoga mat",
    "Foam roller and massage gun": "massage gun",
    "Gym bag and shaker bottle": "gym bag",
    "Lifting straps, belts and gloves": "lifting straps",
    "Adjustable dumbbells and kettlebells": "adjustable dumbbells",
    "Magnesium and sleep supplement": "magnesium glycinate",
    "Sleeping bag and pad": "sleeping bag",
    "Headlamp and camp lighting": "headlamp",
    "Cooler and picnic gear": "cooler",
    "Cycling accessories": "bike lights",
    "Laptop stand and sleeve": "laptop stand",
    "USB-C hub and cables": "usb c hub",
    "Ring light and webcam": "ring light",
    "Storage and organizers": "closet organizer",
    "Desk and home office accessories": "desk organizer",
    "Coffee and tea accessories": "pour over coffee maker",
    "Kitchen gadgets": "air fryer accessories",
    "Wall art and decor": "wall art",
    "Gua sha and facial tools": "gua sha",
    "Body scrub and lotion": "body scrub",
    "Electric toothbrush and whitening": "electric toothbrush",
    "Hair styling tools": "heatless curlers",
    "Lip oil and balm": "lip oil",
    "Dog harness and leash": "dog harness",
    "Automatic pet feeder": "automatic pet feeder",
    "Cat litter and litter mat": "cat litter",
    "Dog chews and treats": "dog chews",
    "Linen summer clothing": "linen shirt",
    "Everyday sneakers": "white sneakers",
    "Smartwatch band": "apple watch band",
    "Slide sandals": "recovery slides",
    "Omega-3 fish oil": "fish oil",
    "Multivitamin gummies": "gummy vitamins",
    "Electrolyte hydration powder": "electrolyte powder",
    "Meal replacement shake": "protein shake",
    "Greens superfood powder": "greens powder",
}


def search_query(name: str) -> str:
    return SEARCH_QUERY_OVERRIDES.get(name, name.lower())
