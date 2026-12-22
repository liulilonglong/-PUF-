"""Dark-field MIM extraction using declared device reference and contrast inversion."""
import cv2
import numpy as np
from PIL import Image,ImageDraw

from .mim_robustness import register_roi

ALGORITHM='mim-dark-v1.0'


def fingerprint(roi, *, threshold_offset=0.):
    if roi is None or roi.ndim!=3 or roi.shape[2]!=3 or roi.dtype!=np.uint8:
        raise ValueError('暗场编码需要8位BGR的有效ROI')
    gray=cv2.cvtColor(roi,cv2.COLOR_BGR2GRAY)
    low,high=np.percentile(gray,(1,99))
    if high-low<10 or float(gray.std())<2:
        raise ValueError('暗场ROI对比度/纹理不足，拒绝生成指纹')
    otsu,mask=cv2.threshold(gray,0,255,cv2.THRESH_BINARY+cv2.THRESH_OTSU)
    effective=float(np.clip(otsu+threshold_offset,0,255))
    if threshold_offset:_,mask=cv2.threshold(gray,effective,255,cv2.THRESH_BINARY)
    fraction=float(np.mean(mask>0))
    if not .0005<fraction<.95:
        raise ValueError('亮斑分割退化：前景比例过低或过高')
    occupancy=cv2.resize(mask,(16,16),interpolation=cv2.INTER_AREA).astype(np.float32)/255
    if int(np.count_nonzero(occupancy))<16:
        raise ValueError('亮斑覆盖网格太少，拒绝以并列排名制造指纹')
    flat=occupancy.ravel()
    rank=np.lexsort((np.arange(256),flat))
    bits=np.zeros(256,dtype=np.uint8);bits[rank[128:]]=1
    return bits,mask,{'otsu_threshold':float(otsu),'effective_threshold':effective,'threshold_offset':float(threshold_offset),'bright_fraction':fraction,
        'contrast_p99_p01':float(high-low),'gray_std':float(gray.std()),
        'occupied_grid_cells':int(np.count_nonzero(occupancy)),
        'forced_balance':True,'foreground_polarity':'bright','grid_size':[16,16]}


def extract(image, reference_features, sift, matcher, *, threshold_offset=0.):
    if image is None or image.ndim!=3 or image.dtype!=np.uint8:
        raise ValueError('暗场图片无法解码为8位BGR图像')
    if reference_features is None:
        raise ValueError('缺少同器件条件1的有效参考ROI；当前暗场流程使用已知器件辅助定位')
    # Inversion is used only for matching against the bright-field reference.
    # Segmentation operates on the actual dark-field ROI, with bright foreground.
    inverse_roi,_,alignment=register_roi(255-image,reference_features,sift,matcher,diagnostics=True)
    roi=255-inverse_roi
    bits,mask,properties=fingerprint(roi,threshold_offset=threshold_offset)
    return bits,roi,mask,{'algorithm':ALGORITHM,'registration':alignment,'segmentation':properties,
        'reference_condition':'1','matching_polarity':'inverted_dark_field',
        'label_assisted':True,'independent_validation':False}


def save_preview(path,image,roi,mask,diagnostics,caption):
    h,w=image.shape[:2];factor=min(420/w,320/h)
    overview=Image.fromarray(cv2.cvtColor(cv2.resize(image,(round(w*factor),round(h*factor))),cv2.COLOR_BGR2RGB))
    canvas=Image.new('RGB',(1100,390),'white');draw=ImageDraw.Draw(canvas)
    canvas.paste(overview,(10,40))
    polygon=diagnostics['registration']['source_roi_polygon']
    points=[(10+x*factor,40+y*factor) for x,y in polygon]
    draw.line(points+[points[0]],fill='red',width=3)
    canvas.paste(Image.fromarray(cv2.cvtColor(roi,cv2.COLOR_BGR2RGB)).resize((300,300)),(450,40))
    canvas.paste(Image.fromarray(mask).convert('RGB').resize((300,300),Image.Resampling.NEAREST),(780,40))
    draw.text((10,12),caption+' / source + ROI',fill='black')
    draw.text((450,12),'Registered dark-field ROI',fill='black')
    draw.text((780,12),'Otsu bright-spot mask',fill='black')
    alignment=diagnostics['registration']
    draw.text((10,360),f"Reference: same declared device / condition 1; inliers {alignment['inliers']}; label-assisted registration",fill='black')
    canvas.save(path)
