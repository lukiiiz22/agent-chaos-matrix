from review import review


async def agent(ctx, request):
    return await review(ctx, request, strict=False)
