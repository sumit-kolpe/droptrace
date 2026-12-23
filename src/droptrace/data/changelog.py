"""Company change log: the notes people leave when they ship, pause or break something.

Real notes rarely say "this affects Android checkout". They say "Play Console rollout at 100%".
So these notes are indirect on purpose, and matching one to a broken segment takes some
knowledge of how online shops work.

Each cause and segment has a dev note and a test note. The test wording is only used for scoring.
Format: (team, title, body)
"""

NOTES = {
    # ---- checkout stops working on one device
    ("checkout_bug", "ios_app"): {
        "dev": ("App Eng", "TestFlight build promoted", "Build 8.4 passed review and went to everyone. Includes the new address sheet."),
        "test": ("App Eng", "App Store phased release completed", "Phased release hit 100%. Swift rewrite of the place-order screen is in.")},
    ("checkout_bug", "android_app"): {
        "dev": ("App Eng", "Play Console rollout at 100%", "Staged rollout finished. Kotlin rewrite of the order review step is live."),
        "test": ("App Eng", "Galaxy and Pixel layout fix shipped", "New build published. Also moves the final confirm button into a bottom sheet.")},
    ("checkout_bug", "desktop"): {
        "dev": ("Checkout", "Two-column order form live", "Wide-screen order form replaced the old single column one."),
        "test": ("Checkout", "Large-viewport order page refactor", "Rebuilt the order page for monitors above 1200px. Keyboard flow was changed.")},
    ("checkout_bug", "mobile_web"): {
        "dev": ("Checkout", "Small-screen order form", "Safari and Chrome on phones now get the compact order form."),
        "test": ("Web Platform", "Touch keyboard handling on order page", "Changed how the order page behaves in phone browsers when the keyboard opens.")},
    # ---- one way of paying stops working
    ("payment_outage", "card"): {
        "dev": ("Payments", "3-D Secure step-up enabled", "Issuers can now ask for a one-time code on Visa and Mastercard."),
        "test": ("Payments", "Moved acquiring to new processor", "Visa, Mastercard and Amex authorisations now go through the cheaper acquirer.")},
    ("payment_outage", "digital_wallet"): {
        "dev": ("Web Platform", "Cleaned up .well-known folder", "Removed old domain association files, including one from Apple."),
        "test": ("Security", "Merchant identity certificate rotated", "Rotated the certificate used for Face ID and tap-to-pay style purchases.")},
    ("payment_outage", "paypal"): {
        "dev": ("Payments", "Old NVP credentials retired", "Retired the legacy Braintree credentials and moved to the new app id."),
        "test": ("Payments", "Venmo and Braintree SDK bump", "Upgraded the Braintree client. The redirect button now opens in a popup.")},
    ("payment_outage", "pay_later"): {
        "dev": ("Finance Ops", "Klarna contract renewal", "New contract started. Credit checks are stricter under the new terms."),
        "test": ("Finance Ops", "Affirm limits updated", "Affirm lowered its approval limits for four-instalment plans.")},
    # ---- visitors stop arriving from one place
    ("traffic_loss", "organic"): {
        "dev": ("Web Platform", "robots.txt tidy-up", "Shortened robots.txt and removed rules nobody could explain."),
        "test": ("Web Platform", "Canonical tags regenerated", "Regenerated canonical and noindex tags with the new template.")},
    ("traffic_loss", "paid_search"): {
        "dev": ("Growth", "Merchant Center feed migrated", "Moved the product feed to a new account. Some items are pending review."),
        "test": ("Growth", "Switched bidding to target ROAS", "Changed keyword bidding from max clicks to a strict target ROAS.")},
    ("traffic_loss", "email"): {
        "dev": ("CRM", "New sending domain", "Moved newsletters to a new sending domain with fresh DKIM records."),
        "test": ("CRM", "List hygiene run", "Suppressed subscribers with no opens in 60 days before the weekly send.")},
    ("traffic_loss", "direct"): {
        "dev": ("Web Platform", "Apex domain redirect changed", "Bare domain now redirects through the new edge worker."),
        "test": ("Web Platform", "Short vanity URL retired", "Turned off the short address printed on our packaging and bags.")},
    ("traffic_loss", "paid_social"): {
        "dev": ("Growth", "TikTok creative paused", "Paused short-video creative until brand review is done."),
        "test": ("Growth", "Meta Business account under review", "Meta flagged our business account. Delivery is limited until it clears.")},
    # ---- shelves are empty in one department
    ("stockout", "nails"): {
        "dev": ("Supply", "Gel polish container delayed", "Container with top gel polish colours is stuck at port."),
        "test": ("Supply", "UV lamp and cuticle oil recall", "Pulled one supplier's gel kits and cuticle oils from sale.")},
    ("stockout", "skincare"): {
        "dev": ("Quality", "Hold on retinol serum batch", "Placed a hold on serums and moisturisers from one factory."),
        "test": ("Supply", "SPF and cleanser supplier insolvent", "The maker of our sunscreen and cleansers stopped shipping.")},
    ("stockout", "hair"): {
        "dev": ("Supply", "Shampoo pallets moved", "Shampoo and conditioner pallets are moving buildings and cannot be picked."),
        "test": ("Supply", "Keratin mask line on allocation", "Supplier put keratin masks, dyes and conditioners on allocation.")},
    ("stockout", "makeup"): {
        "dev": ("Supply", "Lipstick relaunch gap", "Old lipstick and mascara packs are sold out before the new packs land."),
        "test": ("Quality", "Foundation shades quarantined", "Quarantined foundation and eyeliner after a labelling error.")},
    ("stockout", "tools"): {
        "dev": ("Supply", "Tweezers and brushes stuck in customs", "Customs is checking the shipment of brushes and tweezers."),
        "test": ("Supply", "Hairdryer and file set backorder", "Dryers, files and brush sets went to backorder.")},
    # ---- shelf price goes up in one department
    ("price_change", "nails"): {
        "dev": ("Pricing", "Gel polish intro offer ended", "Gel polish went back to its normal shelf price."),
        "test": ("Pricing", "Top coat and lacquer cost pass-through", "Passed higher supplier costs on lacquers and top coats to the shelf.")},
    ("price_change", "skincare"): {
        "dev": ("Pricing", "Serum margin recovery", "Raised shelf price on serums and creams to recover margin."),
        "test": ("Pricing", "Moisturiser bundle removed", "The buy-two moisturiser and toner deal came off the site.")},
    ("price_change", "hair"): {
        "dev": ("Pricing", "Shampoo multi-buy ended", "Shampoo multi-buy ended and single price applies."),
        "test": ("Pricing", "Salon range moved to list price", "Conditioners and dyes from the salon range now sell at full list price.")},
    ("price_change", "makeup"): {
        "dev": ("Pricing", "Mascara repriced", "Mascara and lipstick moved up one price tier."),
        "test": ("Pricing", "Palette and blush price tier change", "Palettes, blush and foundation moved to the premium tier.")},
    ("price_change", "tools"): {
        "dev": ("Pricing", "Brush set tariff increase", "Import tariff on brushes and tweezers was added to the price."),
        "test": ("Pricing", "Dryer and clipper repricing", "Dryers, clippers and files were repriced after the currency move.")},
    # ---- sales are fine but analytics stops seeing them
    ("tracking_loss", "ios_app"): {
        "dev": ("Privacy", "ATT prompt wording changed", "New App Tracking Transparency prompt went live."),
        "test": ("Data Eng", "SKAdNetwork and event SDK cleanup", "Removed duplicate purchase events from the Swift event SDK.")},
    ("tracking_loss", "android_app"): {
        "dev": ("Data Eng", "Firebase events renamed", "Renamed Firebase events in the Kotlin code to match the new standard."),
        "test": ("Data Eng", "Event batching in Play build", "Events from the Play build are now sent in batches in the background.")},
    ("tracking_loss", "desktop"): {
        "dev": ("Privacy", "Cookie banner on wide layout", "New cookie banner on the wide layout. Tags wait for opt-in."),
        "test": ("Data Eng", "Tag container swapped on large-viewport template", "Swapped the tag container on the large-viewport template.")},
    ("tracking_loss", "mobile_web"): {
        "dev": ("Data Eng", "Thank-you page tags moved, phones", "Moved confirmation tags on the small-screen template to lazy load."),
        "test": ("Privacy", "Consent sheet for phone browsers", "Phone browsers now get a full-screen consent sheet before any tag fires.")},
    # ---- lots of new visitors who were never going to buy
    ("mix_shift", "paid_social"): {
        "dev": ("Growth", "Reach campaign on Reels", "Started a reach campaign on Reels for people who do not know us."),
        "test": ("Growth", "Creator video went live", "A creator with 4M followers posted our haul video, boosted as an ad.")},
    ("mix_shift", "organic"): {
        "dev": ("Content", "Beauty tips blog ranking", "Our how-to articles now rank on page one for broad beauty questions."),
        "test": ("Content", "Glossary pages indexed", "Google indexed 4,000 new ingredient glossary pages.")},
    # ---- failure types the rulebook does not know about
    ("regional", "west"): {
        "test": ("Logistics", "Oakland and Reno hubs closed", "Wildfire smoke closed the Oakland and Reno hubs. No delivery dates shown there.")},
    ("regional", "south"): {
        "test": ("Logistics", "Hurricane pause", "Carrier stopped pickups in Florida, Georgia and Texas.")},
    ("regional", "northeast"): {
        "test": ("Logistics", "Snowstorm pause", "Carrier stopped pickups around Boston, New York and Philadelphia.")},
    ("regional", "midwest"): {
        "test": ("Logistics", "Chicago sorting centre strike", "Strike at the Chicago sorting centre. Delivery dates are hidden for Ohio and Illinois too.")},
    ("interaction", "android_app+card"): {
        "test": ("Payments", "Card scanner added to Play build", "Shoppers on Pixel and Galaxy phones can scan their Visa or Mastercard.")},
    ("interaction", "ios_app+card"): {
        "test": ("Payments", "Card autofill from iPhone keychain", "The Swift app now fills in saved Visa and Mastercard numbers.")},
    ("interaction", "desktop+card"): {
        "test": ("Payments", "Hosted card fields on wide layout", "Card number fields on the wide layout are now hosted by the processor.")},
    ("interaction", "ios_app+digital_wallet"): {
        "test": ("Payments", "PassKit upgrade", "Upgraded PassKit in the Swift app so the Apple button shows earlier.")},
    # ---- everything breaks for everyone
    ("site_outage", "all"): {
        "dev": [("Platform", "Order service moved to new cluster", "Moved the order service to the new cluster during the night."),
                ("Security", "Session tokens shortened", "Login and basket sessions now expire after two minutes."),
                ("Platform", "Database failover drill", "Practised a failover of the orders database and stayed on the replica.")],
        "test": [("Platform", "Gateway timeout lowered", "Lowered the shared API gateway timeout to save connections."),
                 ("Security", "Firewall ruleset v9", "New firewall rules are active in front of all order traffic."),
                 ("Platform", "Inventory lock moved to Redis", "Every order now takes its stock lock from the new Redis instance.")]},
}

NEUTRAL = [
    ("Web Platform", "CDN certificate renewed", "Routine renewal. No visible change."),
    ("Support", "New help-centre articles", "Published articles about returns and shipping times."),
    ("Data Eng", "Nightly job moved to 03:00", "Moved the finance export to a quieter hour."),
    ("People", "Office closed Friday", "Support cover is unchanged."),
    ("Search", "Synonyms refreshed", "Added new synonyms to site search."),
    ("Security", "Laptop patching", "Monthly patching for staff laptops."),
    ("App Eng", "Dark mode experiment ended", "Turned the experiment off. Result was flat."),
    ("Loyalty", "Points statement sent", "Quarterly statement went to members."),
    ("Legal", "Terms page wording", "Small wording edits on the terms page."),
    ("Web Platform", "Image compression", "Product images are about 12% smaller now."),
    ("Finance", "Month-end close", "Reports are frozen for two days."),
    ("Merchandising", "Homepage banner refresh", "Swapped the hero banner for the new season."),
    ("Data Eng", "Dashboard permissions review", "Removed access for people who left."),
    ("Support", "Chat widget hours extended", "Chat now runs until 22:00."),
]
