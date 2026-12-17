from django.urls import path

from . import views, stocktake_views

urlpatterns = [
    path("manage/stocktaking/", stocktake_views.stocktake_overview, name="stocktake-overview"),
    path("manage/stocktaking/<int:pk>/", stocktake_views.stocktake_detail, name="stocktake-detail"),
    path("manage/stocktaking/<int:pk>/count/<int:count_id>/", stocktake_views.stocktake_submit_count,
         name="stocktake-submit-count"),
    path("manage/stocktaking/<int:pk>/count/<int:count_id>/ai/", stocktake_views.stocktake_ai_count,
         name="stocktake-ai-count"),
    path("manage/stocktaking/new-product/", stocktake_views.stocktake_quick_product,
         name="stocktake-quick-product"),
    path("manage/stock/", views.stock_list, name="stock-list"),
    path("manage/stock/<int:pk>/", views.stock_history, name="stock-history"),
    path("manage/stock/<int:pk>/adjust/", views.stock_adjust, name="stock-adjust"),
    path("manage/stock/<int:pk>/bottles/", views.bottle_stock, name="bottle-stock"),
    path("manage/stock/<int:pk>/bottles/wastage/", views.bottle_wastage, name="bottle-wastage"),
    path("manage/stock/<int:pk>/bottles/<int:bottle_id>/adjust/", views.bottle_adjust, name="bottle-adjust"),
    path("manage/receiving/", views.receiving_list, name="receiving-list"),
    path("manage/receiving/new/", views.receiving_new, name="receiving-new"),
    path("manage/receiving/<int:pk>/", views.receiving_detail, name="receiving-detail"),
    path("manage/receiving/<int:pk>/print/", views.receiving_print, name="receiving-print"),
]
