"""Cartoon caption art, using the existing workflow's timing and encoder."""
from __future__ import annotations
import math
import re
from PIL import Image, ImageDraw, ImageFont
import render_cards


def _rgba(value):
    return render_cards._rgba(value, 'cartoon color')


def cartoon_card(text, width, height, settings, font_path, font_index):
    ss = 2
    scale = width / 720 * ss
    px = lambda v: round(v * scale)
    mode = settings['cartoon_mode']
    outer = px(settings.get('outer_stroke_width', 3))
    inner = px(settings.get('stroke_width', 5))
    bold = px(settings.get('faux_bold', 1.2))
    total_stroke = outer + inner + bold
    padx = px(settings['padding_x'])
    pady = px(settings['padding_y'])
    dx, dy = px(settings.get('shadow_x', 5)), px(settings.get('shadow_y', 7))
    safe_width = math.floor(width * settings['max_width'] * ss)
    decoration = px(20) if mode == 'electric' else 0
    max_text = safe_width - 2 * padx - 2 * total_stroke - abs(dx) - decoration
    target_size = px(settings['font_size'])
    for size in range(target_size, px(30) - 1, -1):
        font = ImageFont.truetype(font_path, size, index=font_index)
        lines = render_cards._wrap(text, font, max_text)
        bounds = [font.getbbox(line, stroke_width=total_stroke) for line in lines]
        if len(lines) <= 2 and all(font.getlength(line) <= max_text for line in lines):
            break
    else:
        raise ValueError(f'Caption exceeds cartoon layout: {text}')
    line_height = max(b[3]-b[1] for b in bounds)
    gap = px(7)
    text_height = len(lines) * line_height + (len(lines)-1) * gap
    block_width = math.ceil(max(b[2]-b[0] for b in bounds)) + 2*padx
    block_height = text_height + 2*pady
    tail = px(16) if mode == 'bubble' else (px(13) if mode == 'electric' else 0)
    cw = block_width + abs(dx) + decoration
    ch = block_height + abs(dy) + tail
    card = Image.new('RGBA', (cw, ch))
    draw = ImageDraw.Draw(card)
    shadow_color = _rgba(settings['shadow_color'])
    outline = _rgba(settings['stroke_color'])
    outside = _rgba(settings['outer_stroke_color'])
    foreground = _rgba(settings['text_color'])

    if mode == 'bubble':
        border = px(3)
        radius = px(17)
        body = (border, border, block_width-border, block_height-border)
        draw.rounded_rectangle((dx+border, dy+border, block_width+dx-border, block_height+dy-border), radius=radius,
            fill=shadow_color, outline=outline, width=border)
        draw.rounded_rectangle(body, radius=radius, fill=_rgba(settings['background_color']), outline=outline, width=border)
        tx = px(46)
        draw.polygon([(tx, block_height-px(7)), (tx+px(20), block_height-px(7)), (tx+px(8), block_height+px(12))], fill=outline)
        draw.polygon([(tx+px(4), block_height-px(7)), (tx+px(16), block_height-px(7)), (tx+px(8), block_height+px(7))], fill=_rgba(settings['background_color']))
    elif mode == 'electric':
        underline_y = block_height + px(2)
        draw.line((px(16), underline_y+dy, block_width-px(6), underline_y+dy), fill=outline, width=px(9))
        draw.line((px(12), underline_y, block_width-px(10), underline_y), fill=foreground, width=px(5))
        x, y = block_width-px(2), px(16)
        draw.polygon([(x,y-px(10)),(x+px(7),y),(x,y+px(10)),(x-px(7),y)], fill=_rgba(settings['accent_color']), outline=outline, width=px(2))

    positions = []
    for i, (line, box) in enumerate(zip(lines, bounds)):
        left, top, right, bottom = box
        x = (block_width-(right-left))/2-left
        y = pady + i*(line_height+gap) + (line_height-(bottom-top))/2-top
        positions.append((x,y,line))
        if mode != 'bubble':
            for step in range(max(abs(dx),abs(dy)), 0, -1):
                frac = step/max(abs(dx),abs(dy),1)
                draw.text((x+dx*frac,y+dy*frac),line,font=font,fill=shadow_color,
                    stroke_width=total_stroke,stroke_fill=shadow_color)
        draw.text((x,y),line,font=font,fill=outside,stroke_width=total_stroke,stroke_fill=outside)
        draw.text((x,y),line,font=font,fill=outline,stroke_width=inner+bold,stroke_fill=outline)
        draw.text((x,y),line,font=font,fill=foreground,stroke_width=bold,stroke_fill=foreground)

    highlights = settings.get('highlight_words', {})
    if highlights:
        pattern = '|'.join(re.escape(word) for word in sorted(highlights,key=len,reverse=True))
        for x,y,line in positions:
            for match in re.finditer(pattern,line):
                color = _rgba(highlights[match.group()])
                start_x = x + font.getlength(line[:match.start()])
                # Draw a complete matching run, retaining the original baseline.
                # Its outline was already drawn as part of the full line.
                draw.text((start_x,y),match.group(),font=font,fill=color,stroke_width=bold,stroke_fill=color)

    card = card.resize((math.ceil(cw/ss), math.ceil(ch/ss)), Image.Resampling.LANCZOS)
    canvas = Image.new('RGBA',(width,height))
    x = round(width*settings['center_x']-card.width/2)
    y = round(height*settings['center_y']-card.height/2)
    if card.width > width or card.height > height:
        raise ValueError('Cartoon caption is outside the video frame')
    canvas.alpha_composite(card,(max(0,min(width-card.width,x)),max(0,min(height-card.height,y))))
    return canvas
