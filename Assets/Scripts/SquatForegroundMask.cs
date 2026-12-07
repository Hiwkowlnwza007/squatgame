using System;
using UnityEngine;

public sealed class SquatForegroundMask
{
    private readonly Color32[] current;
    private readonly float[] confidence;
    private readonly int[] labels;
    private readonly int[] queue;

    public int Width { get; }
    public int Height { get; }
    public Color32[] Pixels { get; }

    public SquatForegroundMask(int width, int height)
    {
        Width = width;
        Height = height;
        int count = width * height;
        current = new Color32[count];
        Pixels = new Color32[count];
        confidence = new float[count];
        labels = new int[count];
        queue = new int[count];
    }

    public void Sample(Color32[] source, int sourceWidth, int sourceHeight, int rotation)
    {
        for (int y = 0; y < Height; y++)
        {
            float v = (y + 0.5f) / Height;
            for (int x = 0; x < Width; x++)
            {
                float u = (x + 0.5f) / Width;
                float sourceU = u;
                float sourceV = v;
                switch (rotation & 3)
                {
                    case 1: sourceU = 1f - v; sourceV = u; break;
                    case 2: sourceU = 1f - u; sourceV = 1f - v; break;
                    case 3: sourceU = v; sourceV = 1f - u; break;
                }

                int sourceX = Mathf.Min((int)(sourceU * sourceWidth), sourceWidth - 1);
                int sourceY = Mathf.Min((int)(sourceV * sourceHeight), sourceHeight - 1);
                current[x + y * Width] = source[sourceX + sourceY * sourceWidth];
            }
        }
    }

    public void WriteModelInput(float[] input, int side)
    {
        int plane = side * side;
        const float normalize = 2f / 255f;
        for (int y = 0; y < side; y++)
        {
            float sampleY = Mathf.Clamp((1f - (y + 0.5f) / side) * Height - 0.5f, 0, Height - 1);
            int y0 = (int)sampleY;
            int y1 = Math.Min(y0 + 1, Height - 1);
            for (int x = 0; x < side; x++)
            {
                float sampleX = Mathf.Clamp((x + 0.5f) * Width / side - 0.5f, 0, Width - 1);
                int x0 = (int)sampleX;
                int x1 = Math.Min(x0 + 1, Width - 1);
                float fx = sampleX - x0;
                float fy = sampleY - y0;
                Color32 a = current[x0 + y0 * Width];
                Color32 b = current[x1 + y0 * Width];
                Color32 c = current[x0 + y1 * Width];
                Color32 d = current[x1 + y1 * Width];
                int i = x + y * side;
                input[i] = Interpolate(a.r, b.r, c.r, d.r, fx, fy) * normalize - 1f;
                input[i + plane] = Interpolate(a.g, b.g, c.g, d.g, fx, fy) * normalize - 1f;
                input[i + 2 * plane] = Interpolate(a.b, b.b, c.b, d.b, fx, fy) * normalize - 1f;
            }
        }
    }

    public bool TryExtract(float[] probabilities, int side, out RectInt bounds)
    {
        bounds = default;
        int plane = side * side;
        if (probabilities.Length != 2 * plane)
            return false;

        for (int y = 0; y < Height; y++)
        {
            float sy = Mathf.Clamp((1f - (y + 0.5f) / Height) * side - 0.5f, 0, side - 1);
            int y0 = (int)sy;
            int y1 = Math.Min(y0 + 1, side - 1);
            for (int x = 0; x < Width; x++)
            {
                float sx = Mathf.Clamp((x + 0.5f) * side / Width - 0.5f, 0, side - 1);
                int x0 = (int)sx;
                int x1 = Math.Min(x0 + 1, side - 1);
                int i = x + y * Width;
                // Channel 1 is the person; channel 0 is the background.
                confidence[i] = Interpolate(probabilities[plane + x0 + y0 * side],
                    probabilities[plane + x1 + y0 * side], probabilities[plane + x0 + y1 * side],
                    probabilities[plane + x1 + y1 * side], sx - x0, sy - y0);
                labels[i] = confidence[i] >= 0.55f ? -1 : 0;
            }
        }

        int bestLabel = 0;
        int bestCount = 0;
        int label = 0;
        for (int start = 0; start < labels.Length; start++)
        {
            if (labels[start] != -1)
                continue;

            label++;
            int count = 0;
            int minX = Width;
            int maxX = 0;
            int minY = Height;
            int maxY = 0;
            Visit(start, label, ref count);
            for (int read = 0; read < count; read++)
            {
                int pixel = queue[read];
                int x = pixel % Width;
                int y = pixel / Width;
                minX = Math.Min(minX, x);
                minY = Math.Min(minY, y);
                maxX = Math.Max(maxX, x);
                maxY = Math.Max(maxY, y);
                if (x > 0) Visit(pixel - 1, label, ref count);
                if (x + 1 < Width) Visit(pixel + 1, label, ref count);
                if (y > 0) Visit(pixel - Width, label, ref count);
                if (y + 1 < Height) Visit(pixel + Width, label, ref count);
            }

            if (count <= bestCount)
                continue;

            bestCount = count;
            bestLabel = label;
            bounds = new RectInt(minX, minY, maxX - minX + 1, maxY - minY + 1);
        }

        if (bestCount < Math.Max(12, current.Length / 240) || bounds.height < Height / 8)
            return false;

        for (int i = 0; i < current.Length; i++)
        {
            Color32 color = current[i];
            int x = i % Width;
            int y = i / Width;
            int neighbors = 0;
            if (x > 0 && labels[i - 1] == bestLabel) neighbors++;
            if (x + 1 < Width && labels[i + 1] == bestLabel) neighbors++;
            if (y > 0 && labels[i - Width] == bestLabel) neighbors++;
            if (y + 1 < Height && labels[i + Width] == bestLabel) neighbors++;
            if (labels[i] == bestLabel || (labels[i] == 0 && neighbors > 0))
            {
                float feather = Mathf.InverseLerp(0.48f, 0.88f, confidence[i]);
                color.a = (byte)Mathf.RoundToInt(255f * feather);
            }
            else
            {
                color.a = 0;
            }
            Pixels[i] = color;
        }
        bounds = new RectInt(Math.Max(0, bounds.xMin - 1), Math.Max(0, bounds.yMin - 1),
            Math.Min(Width, bounds.xMax + 1) - Math.Max(0, bounds.xMin - 1),
            Math.Min(Height, bounds.yMax + 1) - Math.Max(0, bounds.yMin - 1));
        return true;
    }

    private static float Interpolate(float a, float b, float c, float d, float x, float y)
    {
        return Mathf.Lerp(Mathf.Lerp(a, b, x), Mathf.Lerp(c, d, x), y);
    }

    private void Visit(int index, int label, ref int count)
    {
        if (labels[index] != -1)
            return;

        labels[index] = label;
        queue[count++] = index;
    }
}
