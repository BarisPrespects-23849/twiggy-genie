# Food photos: coverage

**All 46 kinds of dish in the catalogue have a real photograph of their own.** Portions such as "(Large)" share the picture
of their dish. There are no drawings, no generated images, and no photo stands for two dishes.

- **Sources:** Wikimedia Commons and Flickr. **Licences:** 34 × CC BY-SA, 8 × CC BY, 4 × CC0; all allow commercial use and changes.
- **Credits:** author, title, licence, its address and the source of every photo are in `frontend/src/lib/food/credits.json` and
  on the page `/credits`, which the start page links to. The CC BY-SA photos were cropped and graded; the page says so, and
  the changed files stay under the same licence.
- **Look:** one 4:3 crop with a focus point per photo for squares and circles, one grade, at most 1200 × 900. All files together
  7.4 MB; the browser gets a resized version of each.
- **Not a restaurant's own pictures.** The start page says so.
- **Without a photo** (a dish added later): a deep coloured tile with the dish's name, never a similar dish.

Checked by `npm test`: every kind of dish has its own photo, file, credit and a licence that allows changes. Checked by eye:
that each shows the dish. Rejected although the title fitted: a "kathi roll" with pork, a kung pao with cashews (another
allergen than the dish has), gulab jamun with nuts on top, a paneer pulao offered as biryani.

| Dish | File | Pixels | Author | Licence | Remark |
|---|---|---|---|---|---|
| Kadai Paneer | `kadai-paneer.jpg` | 1200 × 900 | Yummy O Yummy | CC BY 2.0 |  |
| Paneer Butter Masala | `paneer-butter-masala.jpg` | 1152 × 864 | K.Sreeram Wiki | CC0 |  |
| Butter Chicken | `butter-chicken.jpg` | 1200 × 900 | stu_spivack | CC BY-SA 2.0 |  |
| Dal Makhani | `dal-makhani.jpg` | 1200 × 900 | Marajozkee | CC BY-SA 4.0 |  |
| Rogan Josh | `rogan-josh.jpg` | 973 × 730 | jlastras | CC BY 2.0 | Right dish, small file (973 px) |
| Chole Bhature | `chole-bhature.jpg` | 1137 × 853 | Sutapa Pal | CC BY-SA 4.0 |  |
| Aloo Paratha | `aloo-paratha.jpg` | 1200 × 900 | Mahi Tatavarty | CC BY-SA 4.0 |  |
| Jeera Rice | `jeera-rice.jpg` | 1024 × 768 | Sonia Goyal Jaipur | CC BY-SA 2.0 |  |
| Masala Dosa | `masala-dosa.jpg` | 973 × 730 | SteveR- | CC BY 2.0 | Right dish, small file (973 px) |
| Mysore Masala Dosa | `mysore-masala-dosa.jpg` | 1200 × 900 | Mike Linksvayer from Oakland, California | CC0 |  |
| Medu Vada | `medu-vada.jpg` | 1200 × 900 | Ravi Talwar | CC BY 2.0 |  |
| Idli Sambar | `idli-sambar.jpg` | 1200 × 900 | Hungerdemon | CC BY-SA 4.0 |  |
| Rava Upma | `rava-upma.jpg` | 1200 × 900 | Upendra Kanda | CC BY 2.0 |  |
| Lemon Rice | `lemon-rice.jpg` | 831 × 623 | Sumit Ramachandra ingale | CC BY-SA 4.0 | Right dish, small file (831 px) |
| Chettinad Chicken | `chettinad-chicken.jpg` | 1190 × 893 | Andy Li | CC0 |  |
| Hyderabadi Chicken Biryani | `hyderabadi-chicken-biryani.jpg` | 1200 × 900 | Dheerajk88 | CC BY-SA 4.0 |  |
| Mutton Biryani | `mutton-biryani.jpg` | 1200 × 900 | Thamizhpparithi Maari | CC BY-SA 4.0 |  |
| Egg Biryani | `egg-biryani.jpg` | 1200 × 900 | Nirav bulsara | CC BY-SA 4.0 |  |
| Veg Dum Biryani | `veg-dum-biryani.jpg` | 1190 × 893 | Farhun Sayyed | CC BY-SA 4.0 |  |
| Veg Hakka Noodles | `veg-hakka-noodles.jpg` | 1200 × 900 | Aparna Balasubramanian | CC BY-SA 4.0 |  |
| Schezwan Fried Rice | `schezwan-fried-rice.jpg` | 1200 × 900 | Vinodbharani27 | CC BY-SA 4.0 |  |
| Egg Fried Rice | `egg-fried-rice.jpg` | 1200 × 900 | Kakei.R | CC BY-SA 2.0 |  |
| Veg Manchurian | `veg-manchurian.jpg` | 1200 × 900 | Mahato Rohit | CC BY-SA 4.0 |  |
| Kung Pao Chicken | `kung-pao-chicken.jpg` | 1200 × 900 | N509FZ | CC BY-SA 4.0 |  |
| Crab Masala | `crab-masala.jpg` | 1200 × 900 | Moheen Reeyad | CC BY-SA 4.0 |  |
| Prawn Curry | `prawn-curry.jpg` | 1200 × 900 | Joegoaukfishcurry2 | CC BY-SA 2.0 | Fair: right dish, plain picture |
| Fish Fry | `fish-fry.jpg` | 1200 × 900 | Nithin bolar k | CC BY-SA 3.0 |  |
| Veg Thali (Coastal) | `veg-thali-coastal.jpg` | 1200 × 900 | Rajeeb Dutta | CC BY-SA 4.0 |  |
| Grilled Chicken Bowl | `grilled-chicken-bowl.jpg` | 1200 × 900 | Famartin | CC BY-SA 4.0 | Weak: grilled chicken with rice and salad on a plate, not in a bowl |
| Millet Khichdi | `millet-khichdi.jpg` | 1200 × 900 | Lopanayak | CC BY-SA 4.0 | Weak: a vegetable khichdi; the source does not say millet |
| Sprouts Chaat | `sprouts-chaat.jpg` | 1200 × 900 | Abhijit Patil | CC BY-SA 4.0 |  |
| Paneer Tikka Salad | `paneer-tikka-salad.jpg` | 1200 × 900 | SuVaM Epicure | CC BY-SA 4.0 | Weak: paneer tikka with onion and herbs, little salad |
| Quinoa Salad | `quinoa-salad.jpg` | 1200 × 900 | Geoff Peters from Vancouver, BC, Canada | CC BY 2.0 |  |
| Pav Bhaji | `pav-bhaji.jpg` | 1200 × 900 | Dforest | CC BY-SA 4.0 |  |
| Vada Pav | `vada-pav.jpg` | 1200 × 900 | Samdhal | CC BY-SA 4.0 |  |
| Dabeli | `dabeli.jpg` | 1200 × 900 | Harikrishnan N | CC BY-SA 4.0 |  |
| Bhel Puri | `bhel-puri.jpg` | 1200 × 900 | stu_spivack | CC BY-SA 2.0 |  |
| Pani Puri | `pani-puri.jpg` | 1200 × 900 | Yusuke Kawasaki | CC BY 2.0 |  |
| Chicken Kathi Roll | `chicken-kathi-roll.jpg` | 1200 × 900 | Deboli Dutta | CC BY-SA 4.0 | Fair: the author calls it an egg chicken roll; no egg can be seen |
| Gulab Jamun | `gulab-jamun.jpg` | 1152 × 864 | Prakrutim | CC BY-SA 4.0 |  |
| Rasmalai | `rasmalai.jpg` | 1200 × 900 | Divya Kudua from Chennai, India | CC BY 2.0 |  |
| Chocolate Brownie | `chocolate-brownie.jpg` | 1200 × 900 | Miansari66 | CC0 |  |
| Peanut Chikki | `peanut-chikki.jpg` | 1200 × 900 | Pinakpani | CC BY-SA 4.0 |  |
| Chilli Paneer | `chilli-paneer.jpg` | 1200 × 900 | Marajozkee | CC BY-SA 4.0 |  |
| Fruit Custard | `fruit-custard.jpg` | 1152 × 864 | Deepesh chadha | CC BY-SA 4.0 |  |
| Paneer Biryani | `paneer-biryani.jpg` | 1200 × 900 | Vis M | CC BY-SA 4.0 | Weak: the paneer can hardly be seen, although the author names it paneer biryani |

## Replace first

Paneer Biryani, Millet Khichdi, Paneer Tikka Salad, Grilled Chicken Bowl. They are not wrong, but someone who knows the dish
would expect more. A replacement must be:

- landscape, at least 1600 × 1200, one dish, dark or neutral table, warm light from the side; no faces, text or logos;
- true to the dish: no egg, meat or fish near a vegetarian dish, no nuts or prawns the recipe does not have;
- under a licence for commercial use and changes (CC0, CC BY, CC BY-SA, a stock licence, or our own). Not NC, not ND.

To swap one: put `dish-name.jpg` in `frontend/photos/` (1200 × 900), run `npm run pictures`, change its entry in `src/lib/food/credits.json`, run `npm test`.
`frontend/public/food/` is made by that command; don't edit it by hand.

This list contains the catalogue's dish names. The dataset itself stays out of the repository.
