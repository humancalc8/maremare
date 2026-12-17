# AI stocktaking, unbarcoded products and interface settings

## AI-assisted stocktaking

1. Open **Stocktaking** from the manager workspace.
2. Create or open a stocktake session.
3. On the product row, take/select a photo using the device camera.
4. Choose **Count with AI**. Groq Vision returns a proposed visible-item count.
5. Review the photo and the estimate, edit the physical quantity if necessary, then choose **Confirm count**.
6. Inventory is only adjusted after the stocktake is approved under the existing stocktake workflow.

The model does not submit counts or post inventory movements. A human must confirm the quantity. AI cannot reliably infer hidden/overlapping stock, so take clear photos and manually verify every estimate.

Configure these values in the private `.env` file:

```dotenv
GROQ_API_KEY=your_groq_api_key
GROQ_VISION_MODEL=qwen/qwen3.8-27b
```

The default vision model is `qwen/qwen3.8-27b`. Keep the API key private. The service sends the uploaded photo to Groq for processing.

## Unbarcoded items

Use **Add unbarcoded item** from Stocktaking. The code suggestion uses the first three alphabetic letters in the product name and can be changed if the code is already in use. Enter the opening quantity, buying cost, selling price and optional product photo.

The cashier can add the item using `quantity*CODE`, for example `12*PLA`. The existing POS cart and inventory service handle price calculation, sale posting and stock deduction. The saved product image is used in the cashier terminal when available.

## Dashboard and remote authorization settings

Managers with `settings.manage` can open **Interface & remote access**. The selected primary, accent, sidebar and surface colours are stored in ShopSettings and applied to the manager workspace. The same screen sets the remote approval email.

The remote approval email must belong to an active manager account. Email delivery still depends on the server's configured Django email backend. Remote approval links are time-limited; only approve requests that the manager recognizes.

## Applying this update

From the project directory, activate the project's virtual environment and run:

```bash
python manage.py migrate
python manage.py check
python manage.py collectstatic --noinput
```

Do not replace an existing private `.env` with `.env.example`. Merge only the `GROQ_VISION_MODEL` setting if it is missing, and keep the existing `GROQ_API_KEY` secret.
