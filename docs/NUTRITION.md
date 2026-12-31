# Nutrition and meal planning
Issue [#26](https://github.com/bsmaha/project12/issues/26), built on [optional features](WELLNESS.md). Code: `nutrition/`. Off until the member turns it on; while it is off, every page here answers 403 and Today, Plan and emails show nothing of it.

## What it does
- **Week** (`/app/meals/`): seven days of meals, linked from Today, the day page and Plan.
- **Meal**: breakfast, lunch, dinner, snack or a name of the member's own, with an optional time, portion, recipe, note, servings to shop for and changes for others at the table.
- **Repeat**: every day, every week or every 2 weeks. A weekly rotation is one weekly meal per slot. **Copy this week** adds a week's meals to up to 8 later weeks, so any week can serve as a template.
- **Record**: eaten, skipped, or something else instead. What was on the plate and nutrition figures can be typed in afterwards; nothing is added up or compared with a target. Figures ticked as an estimate read "about 600 kcal" with an Estimate badge everywhere, also in the export.
- **Recipes** and one **shopping list**.
- **Food preferences**: only asked for after the member opts in there; opting out deletes them.

## How it is stored
A meal is a `wellness.DayEntry` (day, time, title, note, status) plus a `Meal` row for the rest. An entry added with the short "Add entry" form has no `Meal` until it is edited.

`MealRepeat` writes real entries ahead of time (`services.ensure`): at least six weeks, and up to a year when a later week is opened. Pages and `send_reminders` call it before they read. Days that passed without a visit are not filled in afterwards.

| Change | What it touches |
|---|---|
| Only this day | That entry. Later changes to the repeat leave it alone |
| This and later days | Only from today on; the services refuse a past day. The repeat, and its later entries that are still planned and weren't changed on their own. Another day or rhythm ends the repeat and starts a new one |
| Edit a recipe | Planned meals follow it. Past and recorded meals keep a copy of the old one (`kept_recipe`) |
| Undo a record | Clears what was actually eaten (replacement, description, nutrition figures); the plan and the photos stay |
| Delete a recipe | Every meal and repeat that uses it keeps a copy |

## Shopping list
Made from the recipes of the meals in a range of up to 31 days, scaled to the servings to shop for. Skipped meals, leftovers, meals replaced by something else and meals already eaten when the list is made need nothing.

- Ingredients are typed one per line and read by `ingredients.py`. The same name (ignoring case and a plural s) is one item.
- Amounts are added only within g/kg, ml/l, tsp/tbsp, oz/lb, or the same unit. Cups, cans and grams of one ingredient stay separate lines. Nothing is converted by a guess.
- Updating the list keeps the member's own items and keeps a tick while the ticked amount still covers the need. If more is needed, the item opens again and says how much is already there.
- Categories are first guessed from a short word list. Moving an item is remembered.

## Meal photos ([#59](https://github.com/bsmaha/project12/issues/59))
Its own optional feature, `meal_photos`, off by default. It needs this one, and the server switch `P12_PHOTOS`. The code is that of [progress photos](GOOGLE-DRIVE.md): `photos/services.py` takes a `kind`, and each kind has its own table, Drive folder, switch and AI permission.

- **Camera button** on every meal and snack that isn't in the future, on Today, the day page and the week. **Photo of a meal** (`/app/meals/photo/`) lists today's meals, and adds one that wasn't planned: it is put on today at the current time, not recorded as eaten, and the camera page opens. Leaving without a photo leaves that meal, which can be deleted like any other.
- **Add photo** in the short **Add entry** form, once Meal is chosen: it saves the meal first, called "Meal" if it has no name yet, and opens its camera page. So a phone that closes the page while the camera is open loses nothing, and sending the form twice adds one meal. Not for a later day.
- **A photo never marks a meal as eaten.** Only the member does. At most 4 photos a meal, none on a later day or a skipped meal.
- **A meal keeps its photos.** Changing or ending a repeat leaves meals with photos alone, they can't move to a later day, and an import doesn't replace them. Deleting a meal deletes its files from Drive first; if Google doesn't answer, the meal stays, so it can be tried again.
- **Turning it off** hides the buttons and the photos. Nothing is deleted, and turning it on shows them again. Your data deletes them, also while it is off. Deleting nutrition deletes them too.
- **Export** has what was eaten and `estimated`, never photos or file ids.
- **AI** needs a second, separate choice. A connected app can then look at one photo at a time and draft what was eaten; the coach in the app never can. The draft opens as boxes the member corrects, and only what they approve is saved: [MCP.md](MCP.md#meal-photos).

## Allergies
A warning compares words in the title and ingredients with the foods the member wrote down. It can't know what a product contains, and every place that asks for or details them says so.

## Not here
Food databases, retailer links and calorie targets. Your data exports everything above under "Nutrition and meal planning" and deletes it, also while the feature is off. A file can add recipes, repeats and meals ([DATA-EXCHANGE.md](DATA-EXCHANGE.md#optional-features-27)); the shopping list is not imported. AI can read meals or draft them only with the member's own switches ([AI-COACH.md](AI-COACH.md#optional-features-27)).
