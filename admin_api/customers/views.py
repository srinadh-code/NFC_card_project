from django.db.models import Q
from rest_framework.views import APIView

from admin_api.permissions import IsAdminRole
from common.pagination import StandardPagination
from common.response import error, success

from .serializers import AdminCustomerDetailSerializer, AdminCustomerListSerializer
from .services import customer_directory, prefetch_customer_cards




class AdminCustomerListView(APIView):
    permission_classes = [IsAdminRole] 

    def get(self, request):
        qs = customer_directory()

        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(full_name__icontains=search)
                | Q(email__icontains=search)
                | Q(profile__username__icontains=search)
            )

        status_param = request.query_params.get("status", "").strip().lower()
        if status_param == "active":
            qs = qs.filter(is_active=True)
        elif status_param == "inactive":
            qs = qs.filter(is_active=False)

        qs = qs.order_by("-created_at", "-pk")

        paginator = StandardPagination()
        page = paginator.paginate_queryset(qs, request)
        prefetch_customer_cards(page)
        return paginator.get_paginated_response(AdminCustomerListSerializer(page, many=True).data)


class AdminCustomerDetailView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, pk):
        customer = customer_directory(detail=True).filter(pk=pk).first()
        if customer is None:
            return error("Customer not found.", status=404)
        prefetch_customer_cards([customer])

        return success(AdminCustomerDetailSerializer(customer).data)
    
